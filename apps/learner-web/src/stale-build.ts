import { lazy, type ComponentType, type LazyExoticComponent } from 'react';

/**
 * Recover an open page after the frontend was rebuilt: its lazy chunks may
 * point at files of the previous build. Reload once to fetch the new
 * index.html; a timestamp in sessionStorage prevents a reload loop when the
 * chunk is genuinely broken.
 */

const RELOAD_KEY = 'deepdeck.staleBuildReloadAt';
export const RELOAD_GUARD_MS = 60_000;

type ReloadHost = { storage: Pick<Storage, 'getItem' | 'setItem'> | null; reload: () => void; now: () => number };

function defaultHost(): ReloadHost {
  let storage: Storage | null = null;
  try { storage = window.sessionStorage; } catch { storage = null; }
  return { storage, reload: () => window.location.reload(), now: () => Date.now() };
}

const CHUNK_ERRORS = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Unable to preload CSS|Loading (?:CSS )?chunk \S+ failed/i;

export function isChunkLoadError(reason: unknown): boolean {
  const message = reason instanceof Error ? reason.message : typeof reason === 'string' ? reason : '';
  return CHUNK_ERRORS.test(message);
}

/** Reload the page unless it already reloaded for this reason within the guard window. */
export function reloadOnceForStaleBuild(host: ReloadHost = defaultHost()): boolean {
  const now = host.now();
  let last = 0;
  try { last = Number(host.storage?.getItem(RELOAD_KEY) ?? 0) || 0; } catch { last = 0; }
  if (now - last < RELOAD_GUARD_MS) return false;
  try { host.storage?.setItem(RELOAD_KEY, String(now)); } catch { return false; /* no guard means no safe reload */ }
  host.reload();
  return true;
}

/** Listen for Vite's preload failures and unhandled chunk-import rejections. */
export function installStaleBuildRecovery(target: Pick<Window, 'addEventListener'> = window, host?: ReloadHost): void {
  target.addEventListener('vite:preloadError', (event) => {
    if (reloadOnceForStaleBuild(host)) event.preventDefault();
  });
  target.addEventListener('unhandledrejection', (event) => {
    if (isChunkLoadError((event as PromiseRejectionEvent).reason) && reloadOnceForStaleBuild(host)) event.preventDefault();
  });
}

/** React.lazy that reloads the page once instead of failing on a stale chunk. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- mirrors React.lazy's own constraint.
export function lazyWithReload<T extends ComponentType<any>>(factory: () => Promise<{ default: T }>, host?: ReloadHost): LazyExoticComponent<T> {
  return lazy(() => factory().catch((reason: unknown) => {
    // Keep the Suspense fallback visible while the page reloads.
    if (isChunkLoadError(reason) && reloadOnceForStaleBuild(host)) return new Promise<{ default: T }>(() => {});
    throw reason;
  }));
}
