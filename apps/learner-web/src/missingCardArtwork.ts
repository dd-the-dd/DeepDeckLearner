/* eslint-disable @typescript-eslint/no-explicit-any -- Engine's versioned JSON presentation. */
type Card = Record<string, any>;
export type ArtworkRequest = {key: string; name: string; token: boolean; power: string; toughness: string};

/**
 * Cards on screen that have a name but no image: the board, the hands, the
 * zones and the stack, plus `extraCards`, the cards of an open choice (the
 * cards a Ponder or a search shows its chooser, which sit in a hidden zone and
 * so are on none of the scene's lists).
 */
export function missingArtworkRequests(scene: Card, extraCards: Card[] = []): ArtworkRequest[] {
  const cards: Card[] = (scene.players ?? []).flatMap((p: Card) => [
    ...(p.battlefield ?? []), ...(p.hand ?? []), ...(p.zones ?? []).flatMap((z: Card) => z.cards ?? []),
  ]);
  cards.push(...(scene.stack ?? []).map((s: Card) => s.card).filter(Boolean));
  cards.push(...extraCards.filter(Boolean));
  const unique = new Map<string, ArtworkRequest>();
  for (const card of cards) {
    const raw = card.raw ?? card;
    const name = String(card.name ?? raw.name ?? '').trim();
    // Only the final privacy-filtered scene is eligible. In particular never
    // consult an opponent's raw hand, hidden slot, face-down morph or library.
    if (card.faceDown || card.imageUrl || !name || /^(hidden|unknown|library)(?:\s|:|$)/i.test(name)) continue;
    const definitionId = String(raw.definitionId ?? '');
    const key = definitionId || `card-art:${name.normalize('NFKC').toLocaleLowerCase('en-US').replace(/\s+/g, ' ')}`;
    unique.set(key, {key, name, token: Boolean(raw.isToken || /^token:/i.test(definitionId)), power: String(raw.power ?? ''), toughness: String(raw.toughness ?? '')});
  }
  return [...unique.values()].slice(0, 128);
}

const cache = new Map<string, {expires: number; result: Promise<Card | null>}>();
type Pending = {request: ArtworkRequest; resolve: (artwork: Card | null) => void};
let batch: Pending[] = [];
let flushTimer: number | null = null;
const BATCH_SIZE = 75;
const BATCH_WINDOW_MS = 16;

// Every name the table misses within one frame goes out in a single request:
// the Learner looks them up together (one Scryfall call per 75 names) and
// starts fetching their images at once, instead of one round trip per card.
function flush() {
  flushTimer = null;
  while (batch.length) {
    const sent = batch.splice(0, BATCH_SIZE);
    const abort = new AbortController();
    const timer = window.setTimeout(() => abort.abort(), 20000);
    void fetch('/api/v1/catalog/cards/artwork', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({cards: sent.map(({request}) => ({name: request.name, token: request.token, power: request.power, toughness: request.toughness}))}),
      signal: abort.signal,
    })
      .then(async response => response.ok ? (await response.json()).artwork : null)
      .then(
        (artwork: unknown) => sent.forEach((pending, index) => {
          const found = Array.isArray(artwork) ? artwork[index] : null;
          pending.resolve(found?.imageUrl ? found : null);
        }),
        () => sent.forEach(pending => pending.resolve(null)),
      )
      .finally(() => window.clearTimeout(timer));
  }
}

export function resolveMissingArtwork(request: ArtworkRequest): Promise<Card | null> {
  const identity = JSON.stringify([request.name, request.token, request.power, request.toughness]);
  const cached = cache.get(identity);
  if (cached && cached.expires > Date.now()) return cached.result;
  if (batch.length >= 256) return Promise.resolve(null);
  const result = new Promise<Card | null>(resolve => {
    batch.push({request, resolve});
    flushTimer ??= window.setTimeout(flush, BATCH_WINDOW_MS);
  });
  // Metadata only; no disk growth or request on every action. Retry transient
  // failures after five minutes, and bound cache retention across many matches.
  cache.set(identity, {expires: Date.now() + 300000, result});
  if (cache.size > 512) cache.delete(cache.keys().next().value!);
  return result;
}

/** Test seam: forget remembered lookups and any batch not sent yet. */
export function resetMissingArtworkForTests() {
  cache.clear();
  batch = [];
  if (flushTimer !== null) window.clearTimeout(flushTimer);
  flushTimer = null;
}
