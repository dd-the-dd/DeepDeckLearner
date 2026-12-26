import { useEffect, useMemo, useState } from 'react';

import { loadDeckFolders, type DeckFolderGroup, type DeckFormat, type DeckFolders, type DeckSummary } from './api';
import { labelMatch } from './SelectionFilters';

export type { DeckFormat };
export const DECK_FORMATS: readonly DeckFormat[] = ['legacy', 'commander', 'open'];
export const FORMAT_LABELS: Record<DeckFormat, string> = { legacy: 'Legacy', commander: 'Commander', open: 'Open' };
/** The formats played on this computer (the server's `formats.FORMATS`). */
export const isDeckFormat = (format?: string): format is DeckFormat => DECK_FORMATS.includes(format as DeckFormat);
/** Commander tables seat four players; every other format is a duel. */
export const seatCount = (format: DeckFormat) => format === 'commander' ? 4 : 2;
/** Only Legacy is a best of three: the Engine plays single games of Commander and Open. */
export const isBestOfThree = (format: DeckFormat) => format === 'legacy';
export const formatLabel = (format?: string) => FORMAT_LABELS[format as DeckFormat] ?? 'Magic';

/** Filters every deck chooser shares: a format, a set of allowed decks (an agent's mastered
 * pool), and the deck labels. */
export type DeckSearchFilters = { format?: DeckFormat | ''; deckIds?: string[]; tag?: string; collection?: string };
export type DeckSearchSection = { key: string; name: string | null; decks: DeckSummary[] };

let folderRequest: Promise<DeckFolders | null> | null = null;
const listeners = new Set<(folders: DeckFolders | null) => void>();

function requestFolders(): Promise<DeckFolders | null> {
  folderRequest ??= loadDeckFolders().catch(() => { folderRequest = null; return null; });
  return folderRequest;
}

/** Share a fresh grouping with every mounted chooser (after an import or a correction). */
export function publishDeckFolders(folders: DeckFolders | null) {
  folderRequest = Promise.resolve(folders);
  listeners.forEach((listener) => listener(folders));
}

export function refreshDeckFolders(): Promise<DeckFolders | null> {
  folderRequest = null;
  return requestFolders().then((folders) => { listeners.forEach((listener) => listener(folders)); return folders; });
}

/** The server grouping (null while loading or when the server cannot give it). `revision`
 * reloads it, for example when the deck library changed. */
export function useDeckFolders(revision = ''): DeckFolders | null {
  const [folders, setFolders] = useState<DeckFolders | null>(null);
  useEffect(() => {
    let active = true;
    const listener = (value: DeckFolders | null) => { if (active) setFolders(value); };
    listeners.add(listener);
    void requestFolders().then(listener);
    return () => { active = false; listeners.delete(listener); };
  }, []);
  useEffect(() => { if (revision) void refreshDeckFolders(); }, [revision]);
  return folders;
}

export type FolderIndex = { groupOf: Map<string, DeckFolderGroup>; cardsOf: Map<string, string[]> };

export function folderIndex(folders: DeckFolders | null): FolderIndex {
  const groupOf = new Map<string, DeckFolderGroup>();
  const cardsOf = new Map<string, string[]>();
  for (const format of folders?.formats ?? []) for (const group of format.groups) for (const variant of group.variants) {
    groupOf.set(variant.deckId, group);
    cardsOf.set(variant.deckId, variant.cards.map((card) => card.name.toLowerCase()));
  }
  return { groupOf, cardsOf };
}

/** Decks matching the filters and the query (deck name, creator, group name or a card name). */
export function searchDecks(decks: DeckSummary[], index: FolderIndex, query: string, filters: DeckSearchFilters = {}): DeckSummary[] {
  const text = query.trim().toLowerCase();
  const allowed = filters.deckIds ? new Set(filters.deckIds) : null;
  return decks.filter((deck) => (!filters.format || deck.format === filters.format)
    && (!allowed || allowed.has(deck.id))
    && labelMatch(deck, filters.tag, filters.collection)
    && (!text || `${deck.name} ${deck.creator ?? ''} ${index.groupOf.get(deck.id)?.name ?? ''}`.toLowerCase().includes(text)
      || (index.cardsOf.get(deck.id) ?? []).some((card) => card.includes(text))));
}

/** Common decks of two or more variants become headed sections; other decks follow, unheaded. */
export function sectionDecks(decks: DeckSummary[], index: FolderIndex): DeckSearchSection[] {
  const sections = new Map<string, DeckSearchSection>();
  const loose: DeckSummary[] = [];
  for (const deck of decks) {
    const group = index.groupOf.get(deck.id);
    if (!group || group.deckIds.length < 2) { loose.push(deck); continue; }
    const section = sections.get(group.id) ?? { key: group.id, name: group.name, decks: [] };
    section.decks.push(deck);
    sections.set(group.id, section);
  }
  const named = [...sections.values()].sort((a, b) => String(a.name).localeCompare(String(b.name)));
  return loose.length ? [...named, { key: 'loose', name: named.length ? 'Other decks' : null, decks: loose }] : named;
}

/** The shared state of every deck chooser: the query, the filters and the grouped result. */
export function useDeckSearch(decks: DeckSummary[], filters: DeckSearchFilters = {}) {
  const [query, setQuery] = useState('');
  const [format, setFormat] = useState<DeckFormat | ''>('');
  const [tag, setTag] = useState('');
  const [collection, setCollection] = useState('');
  const folders = useDeckFolders();
  const index = useMemo(() => folderIndex(folders), [folders]);
  const scoped = useMemo(() => searchDecks(decks, index, '', filters), [decks, index, filters]);
  const results = useMemo(() => searchDecks(scoped, index, query, { format, tag, collection }), [scoped, index, query, format, tag, collection]);
  const sections = useMemo(() => sectionDecks(results, index), [results, index]);
  const formats = [...new Set(scoped.map((deck) => deck.format).filter(Boolean))] as DeckFormat[];
  const tags = [...new Set(scoped.flatMap((deck) => deck.tags ?? []))].sort();
  const collections = [...new Set(scoped.flatMap((deck) => deck.collections ?? []))].sort();
  return { query, setQuery, format, setFormat, tag, setTag, collection, setCollection, results, sections, formats, tags, collections, index };
}
