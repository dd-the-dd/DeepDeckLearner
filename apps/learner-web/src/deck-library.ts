import type { DeckSummary, DeckWorkspaceSummary, LeagueDeckFolder, LeagueKeyCard, LeagueLibraryDeck } from './api';
import { formatLabel } from './deck-search';

/** The owner tags with a meaning of their own; any other tag is free. */
export const OWNER_TAGS = ['meta', 'contender', 'draft'] as const;
export const DRAFT_TAG = 'draft';
export const TAG_HINTS: Record<string, string> = {
  meta: 'A known metagame list: what our decks and algorithms are measured against',
  contender: 'One of your own decks, built to compete',
  draft: 'Work in progress: left out of a tag series in a tournament',
};

/** The class of a deck tag chip: the owner tags have their own look, any other tag is plain. */
export const tagClass = (tag: string) => `deck-tag deck-tag-${(OWNER_TAGS as readonly string[]).includes(tag) ? tag : 'free'}`;

/** Pseudo folders: decks only on this computer, and other players' decks downloaded here. */
export const LOCAL_FOLDER = 'local:only-here';
export const DOWNLOADED_FOLDER = 'local:downloaded';
const formatFolder = (format: string) => `format:${format}`;

/** One deck on the Decks page, whatever its source. */
export type LibraryRow = {
  key: string;
  /** The League deck, when the deck is on the League. */
  leagueId?: string;
  /** The copy in the deck workshop on this computer. */
  localId?: string;
  /** Another player's deck downloaded here: it can be opened (forked), not tagged or moved. */
  downloaded?: DeckSummary;
  name: string;
  format: string;
  colors: string[];
  main: number | null;
  side: number | null;
  rating: number | null;
  ratingGames: number;
  updatedAt: string;
  tags: string[];
  folderId: string | null;
  keyCards: LeagueKeyCard[];
  /** A copy is on this computer (agents and tables can play it). */
  here: boolean;
  /** The copy here has changes not sent to the League. */
  localChanged: boolean;
  /** The deck's shared Playbook: offered for Legacy and Commander, compiled once built. */
  playbook?: DeckSummary['playbook'];
};

export type LibraryFolder = { id: string; name: string; parentId: string | null; pseudo?: boolean };

const sectionCount = (deck: DeckWorkspaceSummary, sections: string[]) =>
  sections.reduce((sum, section) => sum + (deck.sectionCounts?.[section] ?? 0), 0);

/** The rows and folders of the Decks page. With a League account, the League's decks and folders
 * lead; decks never sent to the League sit in "Only on this computer". Offline, decks are filed by
 * format. Other players' downloaded decks sit in "Downloaded". */
export function libraryRows({ league, workspaces, downloaded }: {
  league: { decks: LeagueLibraryDeck[]; folders: LeagueDeckFolder[] } | null;
  workspaces: DeckWorkspaceSummary[];
  downloaded: DeckSummary[];
}): { rows: LibraryRow[]; folders: LibraryFolder[] } {
  const rows: LibraryRow[] = [];
  const linked = new Set<string>();
  const playbooks = new Map(downloaded.map((deck) => [deck.id, deck.playbook]));
  const byLocal = new Map(workspaces.map((deck) => [deck.id, deck]));
  for (const deck of league?.decks ?? []) {
    if (deck.localDeckId) linked.add(deck.localDeckId);
    const local = deck.localDeckId ? byLocal.get(deck.localDeckId) : undefined;
    rows.push({
      key: `league:${deck.id}`, leagueId: deck.id, localId: deck.localDeckId ?? undefined,
      name: deck.name, format: (deck.format ?? local?.format ?? '').toLowerCase(), colors: deck.colors ?? local?.colors ?? [],
      main: deck.mainCardCount ?? null, side: deck.sideboardCardCount ?? null,
      rating: deck.rating?.value ?? null, ratingGames: deck.rating?.games ?? 0,
      updatedAt: deck.updatedAt ?? '', tags: deck.tags ?? [], folderId: deck.folderId ?? null,
      keyCards: deck.keyCards ?? [], here: Boolean(deck.localDeckId), localChanged: deck.localChanged,
      playbook: deck.localDeckId ? playbooks.get(deck.localDeckId) : undefined,
    });
  }
  for (const deck of workspaces) {
    if (linked.has(deck.id)) continue;
    const format = deck.format ?? 'legacy';
    rows.push({
      key: `local:${deck.id}`, localId: deck.id, name: deck.name, format, colors: deck.colors,
      main: sectionCount(deck, ['main', 'commander', 'companion']), side: sectionCount(deck, ['sideboard']),
      rating: null, ratingGames: 0, updatedAt: deck.updatedAt ?? '', tags: deck.tags ?? [],
      folderId: league ? LOCAL_FOLDER : formatFolder(format),
      keyCards: (deck.keyCards ?? []).map((name) => ({ name })), here: true, localChanged: false,
      playbook: playbooks.get(deck.id) ?? deck.playbook,
    });
  }
  const workspaceIds = new Set(workspaces.map((deck) => deck.id));
  for (const deck of downloaded) {
    if (workspaceIds.has(deck.id) || deck.id.startsWith('localdeck-')) continue;
    rows.push({
      key: `download:${deck.id}`, downloaded: deck, name: deck.name, format: (deck.format ?? '').toLowerCase(), colors: deck.colors,
      main: deck.playableCardCount ?? null, side: null, rating: null, ratingGames: 0, updatedAt: '', tags: [],
      folderId: DOWNLOADED_FOLDER, keyCards: deck.coverCard ? [{ name: deck.coverCard.name, imageUri: deck.coverCard.imageUrl }] : [],
      here: true, localChanged: false, playbook: deck.playbook,
    });
  }
  const folders: LibraryFolder[] = league
    ? league.folders.map((folder) => ({ id: folder.id, name: folder.name, parentId: folder.parentId ?? null }))
    : [...new Set(rows.filter((row) => !row.downloaded).map((row) => row.format))].sort().map((format) => ({ id: formatFolder(format), name: formatLabel(format), parentId: null, pseudo: true }));
  if (league && rows.some((row) => row.folderId === LOCAL_FOLDER)) folders.push({ id: LOCAL_FOLDER, name: 'Only on this computer', parentId: null, pseudo: true });
  if (rows.some((row) => row.folderId === DOWNLOADED_FOLDER)) folders.push({ id: DOWNLOADED_FOLDER, name: 'Downloaded from the League', parentId: null, pseudo: true });
  return { rows, folders };
}

/** Every folder inside `folderId`, itself included. */
export function folderSubtree(folders: LibraryFolder[], folderId: string): Set<string> {
  const ids = new Set([folderId]);
  for (let grew = true; grew;) {
    grew = false;
    for (const folder of folders) if (folder.parentId && ids.has(folder.parentId) && !ids.has(folder.id)) { ids.add(folder.id); grew = true; }
  }
  return ids;
}

export function folderPath(folders: LibraryFolder[], folderId: string | null): LibraryFolder[] {
  const byId = new Map(folders.map((folder) => [folder.id, folder]));
  const path: LibraryFolder[] = [];
  for (let id = folderId; id && byId.has(id) && path.length < 20; id = byId.get(id)!.parentId) path.unshift(byId.get(id)!);
  return path;
}

export type SortKey = 'name' | 'folder' | 'format' | 'colors' | 'main' | 'side' | 'rating' | 'updated' | 'tags';
export type SortDirection = 'asc' | 'desc';
export const COLUMNS: Array<{ key: SortKey; label: string; long: string }> = [
  { key: 'name', label: 'Deck', long: 'Name' },
  { key: 'folder', label: 'Folder', long: 'Folder' },
  { key: 'format', label: 'Format', long: 'Format' },
  { key: 'colors', label: 'Colors', long: 'Colors' },
  { key: 'main', label: 'Main', long: 'Main deck size' },
  { key: 'side', label: 'Side', long: 'Sideboard size' },
  { key: 'rating', label: 'Rating', long: 'Rating' },
  { key: 'updated', label: 'Updated', long: 'Recently updated' },
  { key: 'tags', label: 'Tags', long: 'Tags' },
];
/** A first click sorts text A → Z and numbers or dates from the highest. */
export const firstDirection = (key: SortKey): SortDirection => (['name', 'folder', 'format', 'tags'].includes(key) ? 'asc' : 'desc');

export function sortRows(rows: LibraryRow[], key: SortKey, direction: SortDirection, folderName: (row: LibraryRow) => string = () => ''): LibraryRow[] {
  const value = (row: LibraryRow): string | number => {
    switch (key) {
      case 'name': return row.name.toLocaleLowerCase();
      case 'folder': return folderName(row).toLocaleLowerCase();
      case 'format': return row.format;
      case 'colors': return row.colors.length;
      case 'main': return row.main ?? -1;
      case 'side': return row.side ?? -1;
      case 'rating': return row.rating ?? Number.NEGATIVE_INFINITY;
      case 'updated': return row.updatedAt;
      case 'tags': return row.tags.join(',');
    }
  };
  const sign = direction === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = value(a), y = value(b);
    const order = x < y ? -1 : x > y ? 1 : 0;
    return order * sign || a.name.localeCompare(b.name);
  });
}

export type RowFilters = { format: string; color: string; tag: string; folder: string; here: '' | 'yes' | 'no' };
export const NO_FILTERS: RowFilters = { format: '', color: '', tag: '', folder: '', here: '' };

export function filterRows(rows: LibraryRow[], query: string, filters: RowFilters, folders: LibraryFolder[] = []): LibraryRow[] {
  const text = query.trim().toLocaleLowerCase();
  const inFolder = filters.folder ? folderSubtree(folders, filters.folder) : null;
  return rows.filter((row) => (!text || [row.name, ...row.tags, ...row.keyCards.map((card) => card.name)].some((value) => value.toLocaleLowerCase().includes(text)))
    && (!filters.format || row.format === filters.format)
    && (!filters.color || (filters.color === 'C' ? row.colors.length === 0 : row.colors.includes(filters.color)))
    && (!filters.tag || row.tags.includes(filters.tag))
    && (!inFolder || inFolder.has(row.folderId ?? ''))
    && (!filters.here || (filters.here === 'yes') === row.here));
}

/** A tag on a selection: on every deck, on some, or on none. */
export type TagState = 'true' | 'mixed' | 'false';
export function tagState(rows: LibraryRow[], tag: string): TagState {
  const count = rows.filter((row) => row.tags.includes(tag)).length;
  return count === 0 ? 'false' : count === rows.length ? 'true' : 'mixed';
}

/** Every tag in use, the owner tags first. */
export function allTags(rows: Array<{ tags?: string[] }>): string[] {
  const used = new Set(rows.flatMap((row) => row.tags ?? []));
  return [...OWNER_TAGS, ...[...used].filter((tag) => !(OWNER_TAGS as readonly string[]).includes(tag)).sort()];
}

/** The decks a tag series adds to a tournament: any or all of the tags, never a draft deck
 * (a draft deck enters only when picked by hand). */
export function tagSeries<T extends { tags?: string[] }>(decks: T[], tags: string[], match: 'any' | 'all' = 'any'): T[] {
  if (!tags.length) return [];
  return decks.filter((deck) => {
    const own = deck.tags ?? [];
    if (own.includes(DRAFT_TAG)) return false;
    return match === 'all' ? tags.every((tag) => own.includes(tag)) : tags.some((tag) => own.includes(tag));
  });
}

/** The three cards a tile fans out: the commander first, then the starred cards, then (League
 * decks) the most expensive cards that are not lands, as the League chose them. */
export const tileKeyCards = (row: LibraryRow): LeagueKeyCard[] => row.keyCards.slice(0, 3);

/** The starred key cards kept after an edit: names still in the deck, the commander never starred, at most three. */
export function keptKeyCards(starred: string[], cards: Array<{ name: string; section: string }>): string[] {
  const names = new Set(cards.filter((card) => card.section !== 'considering').map((card) => card.name));
  const commanders = new Set(cards.filter((card) => card.section === 'commander').map((card) => card.name));
  return [...new Set(starred)].filter((name) => names.has(name) && !commanders.has(name)).slice(0, 3);
}

export function toggleKeyCard(starred: string[], name: string): string[] {
  return starred.includes(name) ? starred.filter((item) => item !== name) : starred.length >= 3 ? starred : [...starred, name];
}
