import { startPoll } from './request-guard';

/**
 * The page's single WebSocket to the local controller (/api/v1/live).
 *
 * Every live update travels over it, multiplexed by subscription id, so no
 * long-lived HTTP request ever holds one of the browser's six connections
 * per host (WebSockets use a separate pool). When the socket is down,
 * subscriptions fall back to short polling; nothing long-lived is opened.
 */

export type LiveState = 'idle' | 'connecting' | 'open' | 'down';
export type LiveMessage = { id?: string; op?: string; event?: unknown; data?: unknown; status?: number; error?: string; end?: boolean };
type Handlers = { onMessage: (message: LiveMessage) => void; onDown?: () => void };
type SocketLike = Pick<WebSocket, 'send' | 'close' | 'readyState'> & {
  onopen: ((event: Event) => void) | null;
  onmessage: ((event: MessageEvent) => void) | null;
  onclose: ((event: CloseEvent) => void) | null;
  onerror: ((event: Event) => void) | null;
};

export type LiveSocketOptions = {
  url: () => string;
  token: () => Promise<string>;
  /** Null disables the socket (for example in unit tests): every caller falls back. */
  create: ((url: string) => SocketLike) | null;
  connectTimeoutMs?: number;
  retryMs?: number;
};

let sequence = 0;

export class LiveSocket {
  state: LiveState = 'idle';
  private socket: SocketLike | null = null;
  private ready: Promise<boolean> | null = null;
  private subscriptions = new Map<string, { request: Record<string, unknown>; handlers: Handlers }>();
  /** Subscription ids are unique per page. */
  private listeners = new Set<(state: LiveState) => void>();
  private retryTimer: ReturnType<typeof setTimeout> | undefined;
  private interest = 0;
  private readonly options: LiveSocketOptions;

  constructor(options: LiveSocketOptions) {
    this.options = options;
  }

  private setState(state: LiveState) {
    if (this.state === state) return;
    this.state = state;
    this.listeners.forEach(listener => listener(state));
  }

  onState(listener: (state: LiveState) => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  /** Open (or reuse) the socket. Resolves false when it cannot be used right now. */
  connect(): Promise<boolean> {
    if (this.state === 'open') return Promise.resolve(true);
    if (this.ready) return this.ready;
    const create = this.options.create;
    if (!create) { this.setState('down'); return Promise.resolve(false); }
    clearTimeout(this.retryTimer);
    this.setState('connecting');
    this.ready = new Promise<boolean>(resolve => {
      let settled = false;
      const finish = (ok: boolean) => { if (!settled) { settled = true; clearTimeout(timer); this.ready = null; resolve(ok); } };
      const timer = setTimeout(() => { finish(false); this.socket?.close(); }, this.options.connectTimeoutMs ?? 5_000);
      let socket: SocketLike;
      try { socket = create(this.options.url()); } catch { finish(false); this.down(); return; }
      this.socket = socket;
      socket.onopen = () => {
        void this.options.token().then(token => socket.send(JSON.stringify({ op: 'auth', token })), () => socket.close());
      };
      socket.onmessage = (event) => {
        let message: LiveMessage;
        try { message = JSON.parse(String(event.data)) as LiveMessage; } catch { return; }
        if (message.op === 'ready') {
          this.setState('open');
          finish(true);
          return;
        }
        if (message.id) this.subscriptions.get(message.id)?.handlers.onMessage(message);
      };
      socket.onerror = () => { /* onclose follows */ };
      socket.onclose = () => {
        if (this.socket !== socket) return;
        this.socket = null;
        finish(false);
        this.down();
      };
    });
    return this.ready;
  }

  private down() {
    this.setState('down');
    const affected = [...this.subscriptions.values()];
    this.subscriptions.clear();
    affected.forEach(({ handlers }) => handlers.onDown?.());
    this.scheduleRetry();
  }

  private scheduleRetry() {
    // Try again later while someone still wants live updates (they poll meanwhile).
    clearTimeout(this.retryTimer);
    if (this.interest > 0 && this.options.create) this.retryTimer = setTimeout(() => { if (this.interest > 0) void this.connect(); }, this.options.retryMs ?? 10_000);
  }

  /** Declare a standing need for the socket (a live poll); the socket reconnects while any exist. */
  want(): () => void {
    this.interest += 1;
    let released = false;
    return () => { if (!released) { released = true; this.interest -= 1; } };
  }

  /** Subscribe on the open socket. Call connect() first; returns null when the socket is not open. */
  subscribe(request: Record<string, unknown>, handlers: Handlers): (() => void) | null {
    if (this.state !== 'open' || !this.socket) return null;
    const id = `s${++sequence}`;
    this.subscriptions.set(id, { request, handlers });
    this.socket.send(JSON.stringify({ ...request, op: 'subscribe', id }));
    return () => {
      if (!this.subscriptions.delete(id)) return;
      if (this.state === 'open') this.socket?.send(JSON.stringify({ op: 'unsubscribe', id }));
    };
  }

  /** Close the socket (page unloading). Subscriptions are told it went down; no retry. */
  close() {
    const socket = this.socket;
    this.socket = null;
    this.interest = 0;
    socket?.close();
    if (socket) this.down();
  }

  get subscriptionCount() { return this.subscriptions.size; }
}

type VisibilityHost = Pick<Document, 'hidden' | 'addEventListener' | 'removeEventListener'>;

/**
 * Keep `path` (a local GET route) up to date: pushed over the live socket
 * when it is up, otherwise read with short, non-overlapping polls. Paused
 * while the tab is hidden; stop() ends it.
 */
export function livePoll(
  live: LiveSocket,
  path: string,
  intervalMs: number,
  onData: (data: unknown, status: number) => void,
  fetchOnce: () => Promise<{ data: unknown; status: number }>,
  visibility: VisibilityHost = document,
): () => void {
  let stopped = false;
  let unsubscribe: (() => void) | null = null;
  let stopFallback: (() => void) | null = null;
  const stopAll = () => { unsubscribe?.(); unsubscribe = null; stopFallback?.(); stopFallback = null; };
  const fallback = () => {
    if (stopped || visibility.hidden || stopFallback) return;
    stopFallback = startPoll(async () => {
      const { data, status } = await fetchOnce();
      if (!stopped) onData(data, status);
    }, intervalMs, visibility);
  };
  const viaSocket = async () => {
    if (stopped || visibility.hidden || unsubscribe) return;
    const connected = await live.connect();
    if (stopped || visibility.hidden || unsubscribe) return;
    if (!connected) { fallback(); return; }
    stopFallback?.(); stopFallback = null;
    unsubscribe = live.subscribe({ channel: 'poll', path, intervalMs }, {
      onMessage: message => { if (!stopped && 'status' in message) onData(message.data, message.status ?? 0); },
      onDown: () => { unsubscribe = null; fallback(); },
    });
    if (!unsubscribe) fallback();
  };
  const release = live.want();
  const offState = live.onState(state => { if (state === 'open' && !unsubscribe) void viaSocket(); });
  const onVisibility = () => { if (visibility.hidden) stopAll(); else void viaSocket(); };
  visibility.addEventListener('visibilitychange', onVisibility);
  void viaSocket();
  return () => {
    stopped = true;
    stopAll();
    offState();
    release();
    visibility.removeEventListener('visibilitychange', onVisibility);
  };
}
