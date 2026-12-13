/**
 * Keep the page from freezing on HTTP/1.1 connection exhaustion.
 *
 * Chrome opens at most six connections per host. A request that never
 * finishes keeps its connection forever, and once six are stuck every new
 * fetch queues behind them ("Loading…" forever). The rules:
 *  - live updates use the page's single WebSocket (live-socket.ts), which
 *    does not count against that limit: no long-lived HTTP request at all;
 *  - every read (GET/HEAD) has a deadline (installFetchGuard);
 *  - polls never overlap and pause while the tab is hidden (startPoll).
 */

export const REQUEST_TIMEOUT_MS = 45_000;
/** The SSE assistant stream (non-browser clients) sends a keepalive every 15 s. */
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

function method(input: RequestInfo | URL, init?: RequestInit): string {
  return (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
}

/** SSE or similar streaming request: the kind that holds a connection open. */
function longLived(input: RequestInfo | URL, init?: RequestInit): boolean {
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
  return (headers.get('Accept') ?? '').toLowerCase().includes('text/event-stream');
}

/** Re-wrap a response body so `settle` runs once it is fully read, fails or is cancelled. */
function onBodySettled(response: Response, settle: () => void, mapError: (reason: unknown) => unknown = reason => reason): Response {
  if (!response.body || [101, 204, 205, 304].includes(response.status)) { settle(); return response; }
  const reader = response.body.getReader();
  let done = false;
  const once = () => { if (!done) { done = true; settle(); } };
  const body = new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const part = await reader.read();
        if (part.done) { once(); controller.close(); } else controller.enqueue(part.value);
      } catch (reason) {
        once();
        controller.error(mapError(reason));
      }
    },
    cancel(reason) { once(); return reader.cancel(reason); },
  });
  return new Response(body, { status: response.status, statusText: response.statusText, headers: response.headers });
}

type FetchHost = { fetch: typeof fetch };
const guarded = new WeakSet<object>();
let openStreams = 0;

/**
 * Long-lived HTTP requests this page holds right now. Live updates use the
 * WebSocket, so this must stay 0 while it is up (dev check: see main.tsx).
 */
export function openLongLivedRequests(): number {
  return openStreams;
}

/**
 * Wrap host.fetch: every read (GET/HEAD) is aborted after `ms`, covering the
 * headers and the body (a hung body holds the connection just as long).
 * User actions (POST, PUT, DELETE) are never cut short: aborting does not
 * stop the server, so it would only hide whether the action was applied.
 * Streaming requests are counted by openLongLivedRequests().
 */
export function installFetchGuard(host: FetchHost = window, ms = REQUEST_TIMEOUT_MS): void {
  if (guarded.has(host)) return;
  guarded.add(host);
  const original = host.fetch.bind(host);
  host.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (longLived(input, init)) {
      openStreams += 1;
      let counted = true;
      const release = () => { if (counted) { counted = false; openStreams -= 1; } };
      try { return onBodySettled(await original(input, init), release); }
      catch (reason) { release(); throw reason; }
    }
    const verb = method(input, init);
    if (verb !== 'GET' && verb !== 'HEAD') return original(input, init);
    const deadline = deadlineSignal(ms, init?.signal ?? (input instanceof Request ? input.signal : undefined));
    const timedOut = (reason: unknown) => deadline.signal.reason instanceof RequestTimeoutError ? deadline.signal.reason : reason;
    let response: Response;
    try {
      response = await original(input, { ...init, signal: deadline.signal });
    } catch (reason) {
      deadline.clear();
      throw timedOut(reason);
    }
    return onBodySettled(response, deadline.clear, timedOut);
  }) as typeof fetch;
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
