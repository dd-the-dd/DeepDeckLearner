/**
 * Routes a Scryfall card image through the Learner's image cache
 * (/api/scryfall-images/...), like the table; any other URL is kept as is.
 */
export function cachedScryfallImage(value: string | null | undefined): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' && url.hostname === 'cards.scryfall.io' && !url.username && !url.password && !url.port) {
      return '/api/scryfall-images' + url.pathname + url.search;
    }
  } catch { /* A relative path is already local. */ }
  return value;
}
