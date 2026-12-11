/**
 * Keep the page from freezing on HTTP/1.1 connection exhaustion.
 *
 * Chrome opens at most six connections per host. A request that never
 * finishes keeps its connection forever, and once six are stuck every new
 * fetch queues behind them ("Loading…" forever). Three rules prevent that:
 *  - every read (GET/HEAD) has a deadline (installFetchGuard). User actions
 *    (POST, PUT, DELETE) are never cut short: aborting does not stop the
 *    server, so it would only hide whether the action was applied;
 *  - the page holds at most one long-lived stream at a time (claimStream);
 *  - polls never overlap and pause while the tab is hidden (startPoll).
 */

export const REQUEST_TIMEOUT_MS = 45_000;
/** The assistant stream sends a keepalive every 15 s: three missed ones mean it hung. */
export const STREAM_IDLE_TIMEOUT_MS = 45_000;

export class RequestTimeoutError extends Error {
  constructor(ms: number) {
    super(`The local controller did not answer within ${Math.round(ms / 1000)} s. Nothing was retried automatically.`);
    this.name = 'TimeoutError';
  }
}

/** Abort when either the caller's signal aborts or the deadline passes. */
export function deadlineSignal(ms: number, signal?: AbortSignal | null): { signal: AbortSignal; clear: () => void } {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new RequestTimeoutError(ms)), ms);
  const forward = () => controller.abort(signal?.reason);
  if (signal?.aborted) forward();
  else signal?.addEventListener('abort', forward, { once: true });
  return {
    signal: controller.signal,
    clear: () => { clearTimeout(timer); signal?.removeEventListener('abort', forward); },
  };
}

function exempt(input: RequestInfo | URL, init?: RequestInit): boolean {
  const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
  if (method !== 'GET' && method !== 'HEAD') return true;
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
  return (headers.get('Accept') ?? '').toLowerCase().includes('text/event-stream');
}

type FetchHost = { fetch: typeof fetch };
const guarded = new WeakSet<object>();

/**
 * Wrap host.fetch so every read that is not a stream is aborted after `ms`.
 * The deadline covers the response headers and body: a hung body read
 * would hold the connection just as long as a hung response.
 */
export function installFetchGuard(host: FetchHost = window, ms = REQUEST_TIMEOUT_MS): void {
  if (guarded.has(host)) return;
  guarded.add(host);
  const original = host.fetch.bind(host);
  host.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (exempt(input, init)) return original(input, init);
    const deadline = deadlineSignal(ms, init?.signal ?? (input instanceof Request ? input.signal : undefined));
    let response: Response;
    try {
      response = await original(input, { ...init, signal: deadline.signal });
    } catch (reason) {
      deadline.clear();
      throw deadline.signal.reason instanceof RequestTimeoutError ? deadline.signal.reason : reason;
    }
    if (!response.body || [101, 204, 205, 304].includes(response.status)) { deadline.clear(); return response; }
    // Clear the deadline once the body has been fully read or cancelled.
    const reader = response.body.getReader();
    const body = new ReadableStream<Uint8Array>({
      async pull(controller) {
        try {
          const part = await reader.read();
          if (part.done) { deadline.clear(); controller.close(); } else controller.enqueue(part.value);
        } catch (reason) {
          deadline.clear();
          controller.error(deadline.signal.reason instanceof RequestTimeoutError ? deadline.signal.reason : reason);
        }
      },
      cancel(reason) { deadline.clear(); return reader.cancel(reason); },
    });
    return new Response(body, { status: response.status, statusText: response.statusText, headers: response.headers });
  }) as typeof fetch;
}

let activeStream: AbortController | null = null;

/**
 * Reserve the page's single long-lived stream. Opening a new stream closes
 * the previous one, so the page never holds more than one.
 */
export function claimStream(signal?: AbortSignal): { signal: AbortSignal; release: () => void } {
  activeStream?.abort(new DOMException('Another stream replaced this one.', 'AbortError'));
  const controller = new AbortController();
  activeStream = controller;
  const forward = () => controller.abort(signal?.reason);
  if (signal?.aborted) forward();
  else signal?.addEventListener('abort', forward, { once: true });
  return {
    signal: controller.signal,
    release: () => {
      signal?.removeEventListener('abort', forward);
      if (activeStream === controller) activeStream = null;
    },
  };
}

export function hasActiveStream(): boolean {
  return activeStream !== null && !activeStream.signal.aborted;
}

/** Close the stream when the page is being unloaded (navigation, reload, tab close). */
export function closeStreamsOnPageHide(target: Pick<Window, 'addEventListener'> = window): void {
  target.addEventListener('pagehide', () => activeStream?.abort(new DOMException('The page was closed.', 'AbortError')));
}

type VisibilityHost = Pick<Document, 'hidden' | 'addEventListener' | 'removeEventListener'>;

/**
 * Run `task` now and then every `intervalMs` after the previous run finished.
 * Runs never overlap, so a slow answer cannot pile up requests; while the tab
 * is hidden nothing runs, and showing it again refreshes at once.
 */
export function startPoll(task: () => Promise<unknown> | unknown, intervalMs: number, visibility: VisibilityHost = document): () => void {
  let stopped = false;
  let running = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const schedule = () => {
    clearTimeout(timer);
    if (!stopped && !visibility.hidden) timer = setTimeout(run, intervalMs);
  };
  async function run() {
    if (stopped || running || visibility.hidden) return;
    running = true;
    try { await task(); } catch { /* the task reports its own errors */ }
    finally { running = false; schedule(); }
  }
  const onVisibility = () => { if (visibility.hidden) clearTimeout(timer); else if (!running) void run(); };
  visibility.addEventListener('visibilitychange', onVisibility);
  void run();
  return () => {
    stopped = true;
    clearTimeout(timer);
    visibility.removeEventListener('visibilitychange', onVisibility);
  };
}
