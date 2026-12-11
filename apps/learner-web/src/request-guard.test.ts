import { afterEach, describe, expect, it, vi } from 'vitest';
import { installFetchGuard, openLongLivedRequests, RequestTimeoutError, startPoll } from './request-guard';

afterEach(() => { vi.useRealTimers(); });

function hangingFetch() {
  return vi.fn((_input: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
    init?.signal?.addEventListener('abort', () => reject(init.signal?.reason));
  }));
}

describe('installFetchGuard', () => {
  it('aborts a read that never answers instead of holding the connection', async () => {
    vi.useFakeTimers();
    const original = hangingFetch();
    const host = { fetch: original as unknown as typeof fetch };
    installFetchGuard(host, 1_000);
    const pending = host.fetch('/api/v1/local-competitions');
    const settled = expect(pending).rejects.toBeInstanceOf(RequestTimeoutError);
    await vi.advanceTimersByTimeAsync(1_000);
    await settled;
    expect((original.mock.calls[0][1]?.signal as AbortSignal).aborted).toBe(true);
  });

  it('leaves user actions and event streams without a deadline', async () => {
    vi.useFakeTimers();
    const original = hangingFetch();
    const host = { fetch: original as unknown as typeof fetch };
    installFetchGuard(host, 1_000);
    void host.fetch('/api/v1/jobs', { method: 'POST' });
    void host.fetch('/api/v1/agent-studio/chat/stream', { headers: { Accept: 'text/event-stream' } });
    await vi.advanceTimersByTimeAsync(5_000);
    expect(original.mock.calls.every(([, init]) => !init?.signal?.aborted)).toBe(true);
  });

  it('passes answers through and keeps the caller abort signal working', async () => {
    const host = { fetch: vi.fn(async () => new Response('{"ok":true}', { status: 200 })) as unknown as typeof fetch };
    installFetchGuard(host, 1_000);
    expect(await (await host.fetch('/api/v1/status')).json()).toEqual({ ok: true });
    const hanging = { fetch: hangingFetch() as unknown as typeof fetch };
    installFetchGuard(hanging, 60_000);
    const caller = new AbortController();
    const pending = hanging.fetch('/api/v1/status', { signal: caller.signal });
    caller.abort(new DOMException('left the view', 'AbortError'));
    await expect(pending).rejects.toThrow('left the view');
  });
});

describe('openLongLivedRequests', () => {
  it('counts a streaming request until its body ends', async () => {
    let close!: () => void;
    const stream = new ReadableStream<Uint8Array>({ start(controller) { close = () => controller.close(); } });
    const host = { fetch: vi.fn(async () => new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } })) as unknown as typeof fetch };
    installFetchGuard(host, 1_000);
    const before = openLongLivedRequests();
    const response = await host.fetch('/stream', { headers: { Accept: 'text/event-stream' } });
    expect(openLongLivedRequests()).toBe(before + 1);
    const reading = response.text();
    close();
    await reading;
    expect(openLongLivedRequests()).toBe(before);
  });
});

describe('startPoll', () => {
  function visibility(hidden = false) {
    const listeners = new Set<() => void>();
    return {
      hidden,
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
      fire() { listeners.forEach(listener => listener()); },
      listeners,
    };
  }

  it('never overlaps runs while a request is slow', async () => {
    vi.useFakeTimers();
    let release: () => void = () => {};
    const task = vi.fn(() => new Promise<void>(resolve => { release = resolve; }));
    const page = visibility();
    const stop = startPoll(task, 100, page as unknown as Document);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(task).toHaveBeenCalledTimes(1);
    release();
    await vi.advanceTimersByTimeAsync(100);
    expect(task).toHaveBeenCalledTimes(2);
    stop();
  });

  it('pauses while the tab is hidden, refreshes when shown, and cleans up on stop', async () => {
    vi.useFakeTimers();
    const task = vi.fn(async () => {});
    const page = visibility();
    const stop = startPoll(task, 100, page as unknown as Document);
    await vi.advanceTimersByTimeAsync(0);
    page.hidden = true; page.fire();
    await vi.advanceTimersByTimeAsync(1_000);
    expect(task).toHaveBeenCalledTimes(1);
    page.hidden = false; page.fire();
    await vi.advanceTimersByTimeAsync(0);
    expect(task).toHaveBeenCalledTimes(2);
    stop();
    expect(page.listeners.size).toBe(0);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(task).toHaveBeenCalledTimes(2);
  });
});
