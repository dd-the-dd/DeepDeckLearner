import type { PlaybookSummary } from './api';

export function playbookLabel(book: PlaybookSummary): string {
  const mine = book.myDeck.name || book.myDeck.id;
  return book.opponent ? `${mine} vs ${book.opponent.name || book.opponent.id}` : `${mine} · generic`;
}

/** The `limit` highest-scoring rows, ignoring rows that score nothing. */
export function topEntries<T>(rows: Record<string, T>, score: (row: T) => number, limit = 8): [string, T][] {
  return Object.entries(rows).filter(([, row]) => score(row) > 0)
    .sort(([a, x], [b, y]) => score(y) - score(x) || a.localeCompare(b)).slice(0, limit);
}
