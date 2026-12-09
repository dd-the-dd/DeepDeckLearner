/* eslint-disable @typescript-eslint/no-explicit-any -- Engine actions are versioned JSON protocol values. */

export type TargetPlan = {
  actions: any[];
  index: number;
  keys: string[];
  prompt: string;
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

function decisionsExceptTargets(action: any): Record<string, unknown> | null {
  if (!action?.decisions) return null;
  const targetKeys = new Set(targetKeysForActions([action]));
  return Object.fromEntries(Object.entries(action.decisions).filter(
    ([key]) => !targetKeys.has(key) && !TARGET_IDENTITY_DECISION.test(key),
  ));
}

function sameChoiceExceptTargets(action: any): string {
  return JSON.stringify([
    action?.kind ?? null,
    action?.cardInstanceId ?? null,
    decisionsExceptTargets(action),
  ]);
}

/**
 * The Engine lists one exact action per legal target, for example one
 * "Cast Noxious Revival" per card in every graveyard. Actions that make the
 * same choice apart from their targets become one presentation whose targets
 * are picked on the table, instead of a list of identical labels.
 */
export function targetAlternativePresentations(actions: any[]): any[] {
  const groups = new Map<string, any[]>();
  for (const action of actions) {
    const key = sameChoiceExceptTargets(action);
    groups.set(key, [...(groups.get(key) ?? []), action]);
  }
  return [...groups.values()].flatMap((group) => {
    if (
      group.length < 2 ||
      group.some((action) => action?.engineTargetActions?.length) ||
      group.some((action) => !targetKeysForActions([action]).length)
    ) {
      return group;
    }
    return [{
      ...group[0],
      id: `targets:${group[0].id}`,
      engineTargetActions: group,
      engineTargetKeys: targetKeysForActions(group),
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
export function castingPaymentPresentations(actions: any[]): any[] {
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
    return targetAlternativePresentations(actions);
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

export function tableChoiceCardIds(projection: any): Set<string> {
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

export function targetPlanFromAction(action: any, prompt?: string): TargetPlan | null {
  const actions = action?.engineTargetActions?.length
    ? action.engineTargetActions
    : [action];
  const keys = actionTargetKeys(action);
  if (!keys.length) return null;
  return {
    actions,
    index: 0,
    keys,
    prompt: prompt || targetPrompt(keys[0], action?.label || "Choose a highlighted target."),
  };
}

export function candidateTargetIds(plan: TargetPlan | null): Set<string> {
  const ids = new Set<string>();
  if (!plan) return ids;
  const key = plan.keys[plan.index];
  for (const action of plan.actions) {
    collectProtocolIds(action?.targets?.[key], ids);
  }
  return ids;
}

export function selectPlanTarget(
  plan: TargetPlan,
  entityIds: Iterable<string>,
): { actionId?: string; plan?: TargetPlan } | null {
  const selected = new Set(entityIds);
  const key = plan.keys[plan.index];
  const matching = plan.actions.filter((action) => {
    const candidateIds = new Set<string>();
    collectProtocolIds(action?.targets?.[key], candidateIds);
    return [...candidateIds].some((id) => selected.has(id));
  });
  if (!matching.length) return null;
  if (plan.index === plan.keys.length - 1) {
    return { actionId: matching[0].id };
  }
  return {
    plan: {
      ...plan,
      actions: matching,
      index: plan.index + 1,
      prompt: targetPrompt(plan.keys[plan.index + 1], plan.prompt),
    },
  };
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
