import { afterEach, describe, expect, it, vi } from 'vitest';
import { LiveSocket, livePoll } from './live-socket';
import { installFetchGuard, openLongLivedRequests } from './request-guard';

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

/** A WebSocket stand-in driven by the test as if it were the controller. */
class FakeSocket {
  readyState = 0;
  sent: Array<Record<string, unknown>> = [];
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() { this.readyState = 3; this.onclose?.({} as CloseEvent); }
  push(message: unknown) { this.onmessage?.({ data: JSON.stringify(message) } as MessageEvent); }
  async open() {
    this.readyState = 1;
    this.onopen?.({} as Event);
    await vi.waitFor(() => expect(this.sent[0]).toEqual({ op: 'auth', token: 'fixture' }));
    this.push({ op: 'ready' });
  }
  subscription(channel: string) { return this.sent.find(message => message.op === 'subscribe' && message.channel === channel); }
}

function live() {
  const sockets: FakeSocket[] = [];
  const socket = new LiveSocket({ url: () => 'ws://127.0.0.1:8765/api/v1/live', token: async () => 'fixture', create: () => { const fake = new FakeSocket(); sockets.push(fake); return fake; }, retryMs: 50 });
  return { socket, sockets };
}

function page(hidden = false) {
  const listeners = new Set<() => void>();
  return { hidden, addEventListener: (_: string, l: () => void) => listeners.add(l), removeEventListener: (_: string, l: () => void) => listeners.delete(l), fire() { listeners.forEach(l => l()); } };
}

describe('live socket', () => {
  it('carries the assistant turn with no long-lived HTTP request (dev check)', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    installFetchGuard(globalThis as unknown as { fetch: typeof globalThis.fetch });
    const { socket, sockets } = live();
    const connected = socket.connect();
    await sockets[0].open();
    expect(await connected).toBe(true);
    const { assistantOverSocket } = await import('./api');
    const events: unknown[] = [];
    const turn = assistantOverSocket(socket, { messages: [] }, event => events.push(event));
    const id = sockets[0].subscription('assistant')!.id;
    sockets[0].push({ id, event: { type: 'delta', text: 'Bonjour' } });
    expect(openLongLivedRequests()).toBe(0);
    const result = { message: 'Bonjour', toolEvents: [], agents: [] };
    sockets[0].push({ id, event: { type: 'done', result } });
    expect(await turn).toEqual(result);
    expect(events).toEqual([{ type: 'delta', text: 'Bonjour' }, { type: 'done', result }]);
    expect(fetch).not.toHaveBeenCalled();
    expect(openLongLivedRequests()).toBe(0);
    expect(sockets[0].sent.at(-1)).toEqual({ op: 'unsubscribe', id });
  });

  it('cancels the turn on abort and reports a dropped socket without retrying', async () => {
    const { socket, sockets } = live();
    const connected = socket.connect();
    await sockets[0].open();
    await connected;
    const { assistantOverSocket } = await import('./api');
    const owner = new AbortController();
    const first = assistantOverSocket(socket, {}, () => undefined, owner.signal);
    const id = sockets[0].subscription('assistant')!.id;
    owner.abort();
    await expect(first).rejects.toThrow();
    expect(sockets[0].sent.at(-1)).toEqual({ op: 'unsubscribe', id });
    const second = assistantOverSocket(socket, {}, () => undefined);
    sockets[0].close();
    await expect(second).rejects.toThrow('ended early');
    expect(sockets[0].sent.filter(message => message.channel === 'assistant')).toHaveLength(2);
  });

  it('pushes a polled route over the socket and stops it on unmount or hidden tab', async () => {
    const { socket, sockets } = live();
    const visibility = page();
    const onData = vi.fn();
    const fetchOnce = vi.fn(async () => ({ data: [], status: 200 }));
    const stop = livePoll(socket, '/api/v1/jobs?view=player', 2000, onData, fetchOnce, visibility as unknown as Document);
    await sockets[0].open();
    await vi.waitFor(() => expect(sockets[0].subscription('poll')).toMatchObject({ path: '/api/v1/jobs?view=player', intervalMs: 2000 }));
    const id = sockets[0].subscription('poll')!.id;
    sockets[0].push({ id, status: 200, data: [{ id: 'job-1' }] });
    expect(onData).toHaveBeenCalledWith([{ id: 'job-1' }], 200);
    expect(fetchOnce).not.toHaveBeenCalled();
    visibility.hidden = true; visibility.fire();
    expect(sockets[0].sent.at(-1)).toEqual({ op: 'unsubscribe', id });
    visibility.hidden = false; visibility.fire();
    await vi.waitFor(() => expect(sockets[0].sent.filter(message => message.channel === 'poll')).toHaveLength(2));
    stop();
    expect(sockets[0].sent.at(-1)).toMatchObject({ op: 'unsubscribe' });
    expect(socket.subscriptionCount).toBe(0);
  });

  it('falls back to short polls while the socket is down and returns to it', async () => {
    vi.useFakeTimers();
    const { socket, sockets } = live();
    const onData = vi.fn();
    const fetchOnce = vi.fn(async () => ({ data: 'polled', status: 0 }));
    const stop = livePoll(socket, '/api/v1/local-competitions', 1000, onData, fetchOnce, page() as unknown as Document);
    sockets[0].close();
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchOnce).toHaveBeenCalledTimes(1);
    expect(onData).toHaveBeenCalledWith('polled', 0);
    await vi.advanceTimersByTimeAsync(50);
    expect(sockets).toHaveLength(2);
    sockets[1].readyState = 1;
    sockets[1].onopen?.({} as Event);
    await vi.advanceTimersByTimeAsync(0);
    sockets[1].push({ op: 'ready' });
    await vi.advanceTimersByTimeAsync(0);
    expect(sockets[1].subscription('poll')).toBeTruthy();
    const polls = fetchOnce.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(fetchOnce).toHaveBeenCalledTimes(polls);
    stop();
  });
});
