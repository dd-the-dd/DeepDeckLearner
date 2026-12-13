/**
 * Submits several Engine actions one after another, such as the attackers
 * chosen by Pixi's "Attack all" or withdrawn by "Clear attackers".
 *
 * The Engine declares attackers one at a time, so each step answers a fresh
 * decision: an id the refreshed decision no longer offers is skipped, and the
 * first rejected step stops the sequence (the caller reports the error).
 */
export type SequenceView = {
  decision?: { options?: { id?: string }[] | null } | null;
};

export function offeredActionIds(view: SequenceView | null | undefined): Set<string> {
  return new Set((view?.decision?.options ?? []).map((option) => String(option?.id ?? "")).filter(Boolean));
}

/**
 * Wraps `run` so a call made while a previous one is still running is ignored
 * (resolves `false`): a second click cannot start a second sequence.
 */
export function singleFlight<A extends unknown[]>(
  run: (...args: A) => Promise<unknown> | unknown,
  onRunningChange?: (running: boolean) => void,
): (...args: A) => Promise<boolean> {
  let running = false;
  return async (...args: A) => {
    if (running) return false;
    running = true;
    onRunningChange?.(true);
    try {
      await run(...args);
    } finally {
      running = false;
      onRunningChange?.(false);
    }
    return true;
  };
}

export async function submitActionSequence<V extends SequenceView>(
  view: V,
  actionIds: readonly string[],
  submitOne: (current: V, actionId: string) => Promise<V>,
  onStep?: (next: V) => void,
): Promise<V> {
  let current = view;
  for (const actionId of actionIds) {
    if (!offeredActionIds(current).has(actionId)) continue;
    current = await submitOne(current, actionId);
    onStep?.(current);
  }
  return current;
}
