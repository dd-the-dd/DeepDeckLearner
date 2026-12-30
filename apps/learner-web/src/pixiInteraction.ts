/* eslint-disable @typescript-eslint/no-explicit-any -- Engine actions are versioned JSON protocol values. */
// From source, like the labels: test files mock the "@deepdeck/pixi" package.
import { pixiSetChoice } from "../../../external/deepdeck-pixi/src/helpers/PixiTableChoice.mjs";

/** Engine view `targetPrompts`: by action id, then target key, what the target is chosen for. */
export type TargetPrompts = Record<string, Record<string, string>>;

export type TargetPlan = {
  actions: any[];
  index: number;
  /** What each step chooses: a target, or the objects of one cost (`cost` for `cost:0`, `cost:1`…). */
  keys: string[];
  /** The objects clicked so far for this step, in any order. */
  chosen: string[];
  prompt: string;
  /** The action's own label ("Cast Glaring Aegis from hand"), shown before each Engine prompt. */
  label?: string;
  targetPrompts?: TargetPrompts;
};

export function cardOrderLegend(choice: any): string {
  if (choice?.kind !== "cardOrder") return "";
  const last = Math.max(1, Number(choice.maximum ?? choice.cards?.length ?? 1));
  const prompt = String(choice.prompt ?? "").toLowerCase();
  if (prompt.includes("bottommost first")) {
    return `1 = bottommost card · ${last} = topmost of these cards`;
  }
  if (prompt.includes("topmost first")) {
    return `1 = topmost card · ${last} = deepest of these cards`;
  }
  return `1 = first card in the order · ${last} = last card`;
}

function exactEngineActions(actions: any[]): any[] {
  return actions.flatMap((action) => action?.engineTargetActions?.length
    ? action.engineTargetActions
    : [action]);
}

/** The choice a target key belongs to: `cost` for `cost:0`, `cost:1`… */
function choiceKey(key: string): string {
  return key.replace(/:\d+$/u, "");
}

/** The objects one action takes for a choice, each by the ids a click may give. */
function chosenObjects(action: any, key: string): string[][] {
  const targets = Object.entries(action?.targets ?? {})
    .filter(([target]) => choiceKey(target) === choiceKey(key))
    .map(([, target]) => target);
  const mirrored = action?.decisions?.[key];
  const objects = targets.length ? targets : Array.isArray(mirrored) ? mirrored : [];
  return objects.flatMap((object: unknown) => {
    if (typeof object === "string") return [[object]];
    const ids = new Set<string>();
    collectProtocolIds(object, ids);
    return ids.size ? [[...ids]] : [];
  });
}

function targetKeysForActions(actions: any[]): string[] {
  return [...new Set(actions.flatMap((action) => [
    ...(action?.targetOrder ?? []),
    ...Object.keys(action?.targets ?? {}),
  ]).filter(Boolean))];
}

function paymentLabel(action: any): string {
  const detail = String(action?.label ?? "")
    .split(/\s+—\s+/u)
    .at(-1)
    ?.trim();
  if (!detail || detail === action?.label) return "Pay the mana cost";
  return detail.charAt(0).toUpperCase() + detail.slice(1);
}

// The Oracle Engine mirrors each chosen target into `decisions` (under the
// target's key) and records its identity under `__deepdeck…IdentitiesV1`.
const TARGET_IDENTITY_DECISION = /^__deepdeck\w*IdentitiesV\d+$/u;

function decisionsExceptTargets(action: any, setKeys: string[]): Record<string, unknown> | null {
  if (!action?.decisions) return null;
  const targetKeys = new Set([...targetKeysForActions([action]).flatMap((key) => [key, choiceKey(key)]), ...setKeys]);
  return Object.fromEntries(Object.entries(action.decisions).filter(
    ([key]) => !targetKeys.has(key) && !TARGET_IDENTITY_DECISION.test(key),
  ));
}

function sameChoiceExceptTargets(action: any, setKeys: string[]): string {
  return JSON.stringify([
    action?.kind ?? null,
    action?.cardInstanceId ?? null,
    decisionsExceptTargets(action, setKeys),
  ]);
}

/**
 * The decisions of these actions that hold objects without declaring them as
 * targets: the creatures that crew (`["id", …]`), and "up to two targets" when
 * none is chosen (`[]`, where another action declares targets).
 */
function objectSetKeys(actions: any[], isObject: (id: string) => boolean): string[] {
  const declared = new Set(targetKeysForActions(actions).map(choiceKey));
  return [...new Set(actions.flatMap((action) => Object.entries(action?.decisions ?? {}).flatMap(([key, value]) =>
    Array.isArray(value) && (value.length
      ? value.every((id) => typeof id === "string" && isObject(id))
      : declared.has(key)) ? [key] : [])))];
}

/**
 * The Engine lists one exact action per legal target, for example one
 * "Cast Noxious Revival" per card in every graveyard. Actions that make the
 * same choice apart from their targets become one presentation whose targets
 * are picked on the table, instead of a list of identical labels.
 */
export function targetAlternativePresentations(actions: any[], isObject: (id: string) => boolean = () => false): any[] {
  const groups = new Map<string, any[]>();
  const setKeys = objectSetKeys(actions, isObject);
  for (const action of actions) {
    const key = sameChoiceExceptTargets(action, setKeys);
    groups.set(key, [...(groups.get(key) ?? []), action]);
  }
  return [...groups.values()].flatMap((group) => {
    const keys = [...new Set([
      ...targetKeysForActions(group).map(choiceKey),
      ...setKeys.filter((key) => group.some((action) => action?.decisions?.[key]?.length)),
    ])];
    if (
      group.length < 2 ||
      group.some((action) => action?.engineTargetActions?.length) ||
      !keys.length ||
      // Without a target, only the choice of none ("up to two") belongs with the others.
      group.some((action) => !keys.some((key) => targetKeysForActions([action]).map(choiceKey).includes(key)
        || Array.isArray(action?.decisions?.[key])))
    ) {
      return group;
    }
    return [{
      ...group[0],
      id: `targets:${group[0].id}`,
      engineTargetActions: group,
      engineTargetKeys: keys,
      targets: {},
    }];
  });
}

function exileCardAsTarget(action: any): any {
  const alternativeExileCard = String(action.decisions.alternativeExileCard);
  return {
    ...action,
    targetOrder: [
      "alternativeExileCard",
      ...(action.targetOrder ?? []).filter(
        (key: string) => key !== "alternativeExileCard",
      ),
    ],
    targets: {
      alternativeExileCard: { card: { instanceId: alternativeExileCard } },
      ...(action.targets ?? {}),
    },
  };
}

function exilePaymentLabel(action: any): string {
  const spell = String(action?.label ?? "").split(/\s+[—–-]\s+/u)[0].trim();
  return spell ? `${spell} — exile a card from hand` : "Exile a card from hand";
}

/**
 * Turns the Engine's exact alternative-cost actions into a two-stage visual
 * choice. The submitted action ID remains one of the untouched Engine actions.
 */
export function castingPaymentPresentations(actions: any[], isObject?: (id: string) => boolean): any[] {
  const exactActions = exactEngineActions(actions);
  const manaActions = exactActions.filter(
    (action) => action?.decisions?.useAlternativeCost === false,
  );
  const exileActions = exactActions.filter(
    (action) => action?.decisions?.useAlternativeCost === true &&
      action?.decisions?.alternativeExileCard,
  );
  const exileOnly = exactActions.length > 1 && exactActions.every(
    (action) => action?.decisions?.alternativeExileCard,
  );
  if (exileOnly) {
    // No mana option (e.g. Unmask with no black mana): the exiled card is picked on the table.
    const grouped = targetAlternativePresentations(exactActions.map(exileCardAsTarget));
    return grouped.map((action) => action?.engineTargetActions?.length
      ? { ...action, label: exilePaymentLabel(action) }
      : action);
  }
  if (
    !manaActions.length ||
    !exileActions.length ||
    manaActions.length + exileActions.length !== exactActions.length
  ) {
    return targetAlternativePresentations(actions, isObject);
  }

  const manaTargetKeys = targetKeysForActions(manaActions);
  const manaPresentation = manaTargetKeys.length
    ? {
        ...manaActions[0],
        id: `payment:mana:${manaActions[0].id}`,
        label: paymentLabel(manaActions[0]),
        engineTargetActions: manaActions,
        engineTargetKeys: manaTargetKeys,
        targets: {},
      }
    : {
        ...manaActions[0],
        label: paymentLabel(manaActions[0]),
      };
  const visualExileActions = exileActions.map(exileCardAsTarget);

  return [
    manaPresentation,
    {
      ...visualExileActions[0],
      id: `payment:exile:${visualExileActions[0].id}`,
      label: "Exile a card from hand",
      engineTargetActions: visualExileActions,
      engineTargetKeys: targetKeysForActions(visualExileActions),
      targets: {},
    },
  ];
}

function integerAmount(value: any): number {
  return value?.kind === "integer" && Number.isInteger(value.value) ? Math.max(0, value.value) : 0;
}

function isSourceController(player: any): boolean {
  return player?.kind === "controllerOf" && player?.object?.kind === "self";
}

/** Life one mana ability takes from its controller: paid life plus self-damage or life loss. */
function manaRuleLifeCost(rule: any): number {
  if (rule?.kind !== "manaAbility") return 0;
  const paid = (rule.costs ?? [])
    .filter((cost: any) => cost?.kind === "payLife" && isSourceController(cost.player))
    .reduce((total: number, cost: any) => total + integerAmount(cost.amount), 0);
  const lost = (rule.effects ?? []).reduce((total: number, effect: any) => {
    if (effect?.kind === "dealDamage" && isSourceController(effect.recipient)) return total + integerAmount(effect.amount);
    if (effect?.kind === "loseLife" && isSourceController(effect.player)) return total + integerAmount(effect.amount);
    return total;
  }, 0);
  return paid + lost;
}

/**
 * The life an action's automatic mana payment costs, read from the Engine's
 * payment plan (`decisions.manaPayment`) and the paying sources' mana-ability
 * rules: paid life (Mana Confluence) and damage or life loss to their
 * controller (Ancient Tomb, painlands, City of Brass).
 */
export function paymentLifeCost(action: any, state: any): { life: number; sources: string[] } | null {
  const exact = action?.engineTargetActions?.[0] ?? action;
  const payments = exact?.decisions?.manaPayment;
  if (!Array.isArray(payments)) return null;
  const permanents = new Map<string, any>();
  for (const player of state?.players ?? []) {
    for (const permanent of player?.battlefield ?? []) {
      if (permanent?.instanceId) permanents.set(String(permanent.instanceId), permanent);
    }
  }
  let life = 0;
  const sources: string[] = [];
  for (const payment of payments) {
    if (!payment?.sourceId) continue;
    const source = permanents.get(String(payment.sourceId));
    const rule = source?.definition?.rules?.[Number(payment.ruleIndex)];
    const paidLife = Number.isInteger(payment.lifePaid) ? Math.max(0, payment.lifePaid) : 0;
    const lost = rule?.kind === "manaAbility"
      ? Math.max(paidLife, manaRuleLifeCost(rule))
      : paidLife;
    if (lost <= 0) continue;
    life += lost;
    sources.push(String(source?.definition?.name ?? payment.sourceId));
  }
  return life > 0 ? { life, sources } : null;
}

/** "pays 2 life (Ancient Tomb)", "pays 2 life (City of Brass ×2)", or "". */
export function paymentLifeWarning(action: any, state: any): string {
  const cost = paymentLifeCost(action, state);
  if (!cost) return "";
  const counts = new Map<string, number>();
  for (const name of cost.sources) counts.set(name, (counts.get(name) ?? 0) + 1);
  const names = [...counts].map(([name, count]) => count > 1 ? `${name} ×${count}` : name);
  return `pays ${cost.life} life (${names.join(", ")})`;
}

const TABLE_CARD_KEY = "tableCard";

function sameChoiceExceptSourceCard(action: any): string {
  const card = action?.cardInstanceId;
  const decisions = Object.fromEntries(Object.entries(action?.decisions ?? {}).map(([key, value]) => [
    key,
    value === card || (Array.isArray(value) && value.length === 1 && value[0] === card)
      ? "<card>"
      : value,
  ]));
  return JSON.stringify([action?.kind ?? null, action?.label ?? null, decisions]);
}

/**
 * Untargeted choices that the Engine labels identically and that differ only
 * by the card they act on, such as "Keep Samut" for each copy under the legend
 * rule or "Dredge Life from the Loam" for each copy in the graveyard. They
 * become one choice made by clicking the highlighted card on the table.
 */
export function sameLabelCardPresentations(actions: any[]): any[] {
  const groups = new Map<string, any[]>();
  for (const action of actions) {
    const key = sameChoiceExceptSourceCard(action);
    groups.set(key, [...(groups.get(key) ?? []), action]);
  }
  const grouped = new Map<any, any>();
  for (const group of groups.values()) {
    const cards = new Set(group.map((action) => action?.cardInstanceId).filter(Boolean));
    if (
      group.length < 2 ||
      cards.size !== group.length ||
      group.some((action) => actionTargetKeys(action).length)
    ) {
      continue;
    }
    grouped.set(group[0], {
      ...group[0],
      id: `card:${group[0].id}`,
      tableCardChoice: true,
      engineTargetActions: group.map((action) => ({
        ...action,
        targetOrder: [TABLE_CARD_KEY],
        targets: { [TABLE_CARD_KEY]: { card: { instanceId: action.cardInstanceId } } },
      })),
      engineTargetKeys: [TABLE_CARD_KEY],
      targets: {},
    });
    group.slice(1).forEach((action) => grouped.set(action, null));
  }
  return actions.flatMap((action) => {
    if (!grouped.has(action)) return [action];
    const presentation = grouped.get(action);
    return presentation ? [presentation] : [];
  });
}

/** The cards chosen by clicking them on the table; `piles`: in a graveyard or in exile too, whose viewer opens. */
export function tableChoiceCardIds(projection: any, piles = false): Set<string> {
  const ids = new Set<string>();
  const addCard = (card: any) => {
    const id = card?.id ?? card?.instanceId;
    if (id) ids.add(String(id));
  };
  for (const player of projection?.players ?? []) {
    (player.zones?.hand ?? []).forEach(addCard);
    const battlefield = player.zones?.battlefield ?? {};
    (battlefield.lands ?? []).forEach(addCard);
    (battlefield.creatures ?? []).forEach(addCard);
    (battlefield.nonCreaturePermanents ?? []).forEach(addCard);
    (player.zones?.commandZone?.cards ?? []).forEach(addCard);
    if (piles) {
      (player.zones?.graveyard?.cards ?? []).forEach(addCard);
      (player.zones?.exile?.cards ?? []).forEach(addCard);
    }
  }
  for (const item of projection?.stack ?? []) addCard(item?.card);
  return ids;
}

function collectProtocolIds(value: unknown, ids: Set<string>, parentKey = "") {
  if (typeof value === "string") {
    const key = parentKey.toLowerCase();
    if (key === "id" || key.endsWith("id")) ids.add(value);
    return;
  }
  if (Array.isArray(value)) {
    value.forEach((item) => collectProtocolIds(item, ids, parentKey));
    return;
  }
  if (!value || typeof value !== "object") return;
  Object.entries(value).forEach(([key, item]) => collectProtocolIds(item, ids, key));
}

export function actionTargetKeys(action: any): string[] {
  return [...new Set([
    ...(action?.engineTargetKeys ?? []),
    ...(action?.targetOrder ?? []),
    ...Object.keys(action?.targets ?? {}),
  ].filter(Boolean))];
}

function targetPrompt(key: string, fallback: string): string {
  if (key === "alternativeExileCard") return "Choose a highlighted card to exile from your hand.";
  // Whom a creature attacks: said in full, the board outlines them.
  if (key === "defender") return `${fallback}: click the player, planeswalker or battle to attack, outlined in red.`;
  if (key === TABLE_CARD_KEY) return `${fallback} — click the highlighted card you mean.`;
  if (/^sacrifice/iu.test(key)) return "Choose a highlighted permanent to sacrifice.";
  if (key.toLowerCase().includes("player")) return "Choose a highlighted player.";
  if (key.toLowerCase().includes("stack") || key.toLowerCase().includes("spell")) {
    return "Choose a highlighted spell on the stack.";
  }
  if (key.toLowerCase().includes("permanent")) return "Choose a highlighted permanent.";
  if (key.toLowerCase().includes("card")) return "Choose a highlighted card.";
  return fallback;
}

/**
 * What the Engine says the target `key` of these actions is chosen for
 * ("Enchant: choose a creature", "Tap: choose a creature an opponent
 * controls"), after the action's label; "" when the Engine sent none.
 */
function engineTargetPrompt(actions: any[], key: string, label: string | undefined, prompts?: TargetPrompts): string {
  const prompt = actions
    .map((action) => prompts?.[String(action?.id)]?.[key] ?? prompts?.[String(action?.id)]?.[`${key}:0`])
    .find((text) => typeof text === "string" && text.length > 0);
  if (!prompt) return "";
  return label ? `${label} · ${prompt}` : prompt;
}

export function targetPlanFromAction(action: any, prompt?: string, targetPrompts?: TargetPrompts): TargetPlan | null {
  const actions = action?.engineTargetActions?.length
    ? action.engineTargetActions
    : [action];
  const keys = [...new Set(actionTargetKeys(action).map(choiceKey))];
  if (!keys.length) return null;
  const label = typeof action?.label === "string" ? action.label : undefined;
  return {
    actions,
    chosen: [],
    index: 0,
    keys,
    label,
    prompt: prompt
      || engineTargetPrompt(actions, keys[0], label, targetPrompts)
      || targetPrompt(keys[0], label || "Choose a highlighted target."),
    targetPrompts,
  };
}

/** Each action's objects for the current step, named by their first id. */
function stepOptions(plan: TargetPlan): string[][] {
  return plan.actions.map((action) => chosenObjects(action, plan.keys[plan.index]).map(([id]) => id));
}

/** How far the current step is: what may still be chosen, how many, and whether that is enough. */
export function targetPlanStep(plan: TargetPlan): { complete: boolean; legal: string[]; maximum: number; minimum: number } {
  const { complete, ...step } = pixiSetChoice(stepOptions(plan), plan.chosen);
  return { ...step, complete: complete.length > 0 };
}

export function candidateTargetIds(plan: TargetPlan | null): Set<string> {
  if (!plan) return new Set();
  const legal = new Set(targetPlanStep(plan).legal);
  return new Set(plan.actions.flatMap((action) => chosenObjects(action, plan.keys[plan.index]))
    .filter(([id]) => legal.has(id))
    .flat());
}

/** Clicks an object of the current step: chosen, or put back. A step of exactly one is then done. */
export function selectPlanTarget(
  plan: TargetPlan,
  entityIds: Iterable<string>,
): { actionId?: string; plan?: TargetPlan } | null {
  const clicked = new Set(entityIds);
  const objects = plan.actions.flatMap((action) => chosenObjects(action, plan.keys[plan.index]))
    .filter((ids) => ids.some((id) => clicked.has(id)))
    .map(([id]) => id);
  const back = objects.find((id) => plan.chosen.includes(id));
  if (back) return { plan: { ...plan, chosen: plan.chosen.filter((id) => id !== back) } };
  const step = targetPlanStep(plan);
  const legal = objects.find((id) => step.legal.includes(id));
  if (!legal) return null;
  const chosen = { ...plan, chosen: [...plan.chosen, legal] };
  return step.maximum === 1 ? confirmPlanStep(chosen) : { plan: chosen };
}

/** Ends the current step with what is chosen, when the Engine offers exactly that set. */
export function confirmPlanStep(plan: TargetPlan): { actionId?: string; plan?: TargetPlan } | null {
  const matching = pixiSetChoice(stepOptions(plan), plan.chosen).complete.map((index) => plan.actions[index]);
  if (!matching.length) return null;
  if (plan.index === plan.keys.length - 1) return { actionId: matching[0].id };
  const next: TargetPlan = {
    ...plan,
    actions: matching,
    chosen: [],
    index: plan.index + 1,
    prompt: engineTargetPrompt(matching, plan.keys[plan.index + 1], plan.label, plan.targetPrompts)
      || targetPrompt(plan.keys[plan.index + 1], plan.prompt),
  };
  // Nothing to choose there with what was chosen before.
  return targetPlanStep(next).maximum === 0 ? confirmPlanStep(next) : { plan: next };
}

export function castingXNumberChoice(actions: any[]): {
  minimum: number;
  maximum: number;
  options: Map<number, any>;
} | null {
  if (actions.length < 2) return null;
  const options = new Map<number, any>();
  for (const action of actions) {
    const value = action?.decisions?.xValue;
    if (!Number.isInteger(value) || options.has(value)) return null;
    options.set(value, action);
  }
  const values = [...options.keys()].sort((left, right) => left - right);
  const minimum = values[0];
  const maximum = values.at(-1)!;
  if (values.length !== maximum - minimum + 1) return null;
  return { minimum, maximum, options };
}

export function selectOnlyAttackDefender(
  action: any,
  plan: TargetPlan | null,
): { actionId?: string; plan?: TargetPlan } | null {
  if (
    action?.kind !== "declareAttacker" ||
    !plan ||
    plan.keys[plan.index] !== "defender"
  ) {
    return null;
  }
  const targets = candidateTargetIds(plan);
  if (targets.size !== 1) return null;
  return selectPlanTarget(plan, targets);
}

export function clickedEntityIds(value: any): string[] {
  const ids = new Set<string>();
  collectProtocolIds(value, ids);
  for (const candidate of [
    value?.id,
    value?.key,
    value?.instanceId,
    value?.card?.id,
    value?.card?.instanceId,
  ]) {
    if (candidate) ids.add(String(candidate));
  }
  return [...ids];
}

/**
 * Splits the decision's direct actions between the table-target palette and
 * the plain choice palette. Card choices made on the table stay with the plain
 * choices they are offered alongside (e.g. "Dredge" next to "Draw normally"),
 * and only start on their own when nothing else is offered.
 */
export function decisionPanelActions(
  presentations: any[],
  structuredChoice = false,
): { abstract: any[]; automatic: any | null; visual: any[] } {
  const actions = sameLabelCardPresentations(presentations);
  const visual = actions.filter(
    (action) => !action?.tableCardChoice && actionTargetKeys(action).length > 0,
  );
  const abstract = structuredChoice ? [] : actions.filter((action) =>
    action?.kind !== "passPriority" &&
    (action?.tableCardChoice || actionTargetKeys(action).length === 0));
  const automatic = visual.length === 1 && abstract.length === 0
    ? visual[0]
    : visual.length === 0 && abstract.length === 1 && abstract[0]?.tableCardChoice
      ? abstract[0]
      : null;
  return { abstract, automatic, visual };
}
