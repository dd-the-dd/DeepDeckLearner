import { describe, expect, it, vi } from 'vitest';
import { installStaleBuildRecovery, isChunkLoadError, reloadOnceForStaleBuild, RELOAD_GUARD_MS } from './stale-build';

function host(now = 1_000_000) {
  const values = new Map<string, string>();
  return {
    storage: { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => { values.set(key, value); } },
    reload: vi.fn(),
    now: vi.fn(() => now),
  };
}

describe('stale build recovery', () => {
  it('recognises chunk import failures only', () => {
    expect(isChunkLoadError(new TypeError('Failed to fetch dynamically imported module: /assets/LocalPixiTable-abc.js'))).toBe(true);
    expect(isChunkLoadError(new TypeError('Importing a module script failed.'))).toBe(true);
    expect(isChunkLoadError(new Error('Unable to preload CSS for /assets/x.css'))).toBe(true);
    expect(isChunkLoadError(new Error('Deck not found'))).toBe(false);
  });

  it('reloads once, then refuses to loop within the guard window', () => {
    const page = host();
    expect(reloadOnceForStaleBuild(page)).toBe(true);
    expect(reloadOnceForStaleBuild(page)).toBe(false);
    expect(page.reload).toHaveBeenCalledTimes(1);
    page.now.mockReturnValue(1_000_000 + RELOAD_GUARD_MS);
    expect(reloadOnceForStaleBuild(page)).toBe(true);
    expect(page.reload).toHaveBeenCalledTimes(2);
  });

  it('does not reload without a place to store the guard', () => {
    const page = { ...host(), storage: { getItem: () => null, setItem: () => { throw new Error('blocked'); } } };
    expect(reloadOnceForStaleBuild(page)).toBe(false);
    expect(page.reload).not.toHaveBeenCalled();
  });

  it('handles vite:preloadError and unhandled chunk rejections', () => {
    const page = host();
    const target = new EventTarget();
    installStaleBuildRecovery(target as unknown as Window, page);
    const preload = new Event('vite:preloadError', { cancelable: true });
    target.dispatchEvent(preload);
    expect(preload.defaultPrevented).toBe(true);
    expect(page.reload).toHaveBeenCalledTimes(1);
    const rejection = Object.assign(new Event('unhandledrejection', { cancelable: true }), { reason: new TypeError('Failed to fetch dynamically imported module: x') });
    target.dispatchEvent(rejection);
    expect(rejection.defaultPrevented).toBe(false); // guard: no second reload
    expect(page.reload).toHaveBeenCalledTimes(1);
  });
});
