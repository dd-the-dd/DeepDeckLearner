import { useEffect, useMemo, useRef, useState, type FormEvent, type MouseEvent, type ReactNode } from 'react';

import ConfirmPanel from './ConfirmPanel';
import { DeckPlaybookBadge } from './DeckPlaybookStatus';
import { ManaColors } from './DeckVisuals';
import TagChip from './DeckTag';
import EmptyState from './EmptyState';
import Notice from './Notice';
import Segmented from './Segmented';
import {
  createDeckFolder, deleteDeckWorkspaces, deleteLeagueDecks, moveDecksToFolder, pullDecks, tagDecks,
  type DeckLibrary as LeagueLibrary, type DeckSummary, type DeckWorkspaceSummary,
} from './api';
import {
  COLUMNS, DRAFT_TAG, NO_FILTERS, allTags, tagClass, filterRows, firstDirection, folderPath,
  libraryRows, sortRows, tagSeries, tagState, tileKeyCards, type LibraryFolder, type LibraryRow, type RowFilters,
  type SortDirection, type SortKey,
} from './deck-library';
import { formatLabel, type DeckFormat } from './deck-search';
import FormatPicker from './FormatPicker';
import { cachedScryfallImage } from './scryfall-image';
import './deck-library.css';

type View = 'folders' | 'all';
type Layout = 'tiles' | 'list';
type Menu = 'stamp' | 'tags' | 'move' | 'sort' | 'pull' | 'folder' | null;
const PREFS = 'deepdeck.deckLibrary';
const folderKey = (id: string) => `folder:${id}`;

function loadPrefs(): { view: View; layout: Layout; sort: SortKey; direction: SortDirection } {
  const fallback = { view: 'folders' as View, layout: 'tiles' as Layout, sort: 'updated' as SortKey, direction: 'desc' as SortDirection };
  try { return { ...fallback, ...JSON.parse(window.localStorage.getItem(PREFS) ?? '{}') }; } catch { return fallback; }
}


/** A tri-state tick box: a real checkbox for screen readers, drawn as the site draws it. */
function Tick({ state, label, onChange, disabled = false }: { state: 'true' | 'false' | 'mixed'; label: string; onChange: () => void; disabled?: boolean }) {
  return <button type="button" role="checkbox" aria-checked={state} aria-label={label} className="dl-tick" disabled={disabled} onClick={onChange}>
    <span aria-hidden="true">{state === 'true' ? '✓' : state === 'mixed' ? '–' : ''}</span>
  </button>;
}

function KeyCardFan({ row }: { row: LibraryRow }) {
  const cards = tileKeyCards(row);
  return <div className="dl-fan" role="img" aria-label={cards.length ? `Key cards: ${cards.map((card) => card.name).join(', ')}` : 'No key cards yet'}>
    {cards.map((card, index) => {
      const image = cachedScryfallImage(card.imageUri ?? undefined);
      return <span key={card.name} className={`dl-key dl-key-${index}`} title={card.commander ? `${card.name} · commander` : card.name}>
        {image ? <img src={image} alt="" loading="lazy" decoding="async" /> : <b>{card.name}</b>}
        {card.commander && <small>Commander</small>}
      </span>;
    })}
  </div>;
}

const date = (value: string) => { const parsed = value ? new Date(value) : null; return parsed && !Number.isNaN(parsed.getTime()) ? parsed.toLocaleDateString() : '—'; };
const rating = (row: LibraryRow) => (row.rating == null ? '—' : row.rating.toFixed(1));
const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;

/** The Decks page library, shaped like the site's: one selection bar, Folders | All decks,
 * Tiles | List, sortable and filterable columns, owner tags and key cards. With a League
 * account the League's decks and folders lead; offline, the decks on this computer by format. */
export default function DeckLibrary({ league, leagueError, loading = false, connected, workspaces, downloaded, onOpenLocal, onOpenDownloaded, onCreate, onChanged }: {
  league: LeagueLibrary | null;
  leagueError?: string;
  /** The League listing is on its way: say so instead of showing an empty or a partial library. */
  loading?: boolean;
  connected: boolean;
  workspaces: DeckWorkspaceSummary[];
  downloaded: DeckSummary[];
  onOpenLocal: (deckId: string) => void | Promise<void>;
  onOpenDownloaded: (deck: DeckSummary) => void | Promise<void>;
  onCreate: () => void;
  /** Reload the League listing and the local library after a change. */
  onChanged: () => Promise<void>;
}) {
  const prefs = useMemo(loadPrefs, []);
  const [view, setView] = useState<View>(prefs.view);
  const [layout, setLayout] = useState<Layout>(prefs.layout);
  const [sort, setSort] = useState<SortKey>(prefs.sort);
  const [direction, setDirection] = useState<SortDirection>(prefs.direction);
  const [openedFolder, setFolder] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [filters, setFilters] = useState<RowFilters>(NO_FILTERS);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [menu, setMenu] = useState<Menu>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'success' | 'error' | 'warn'; text: ReactNode } | null>(null);
  const [newName, setNewName] = useState('');
  const [localOnlyWarning, setLocalOnlyWarning] = useState('');
  const [pullTags, setPullTags] = useState<string[]>(['meta', 'contender']);
  const [pullAll, setPullAll] = useState(false);
  useEffect(() => { try { window.localStorage.setItem(PREFS, JSON.stringify({ view, layout, sort, direction })); } catch { /* storage is optional */ } }, [view, layout, sort, direction]);

  const [showOthers, setShowOthers] = useState(false);
  /** The tag stamp: each click on a deck puts this tag on it, or takes it off. */
  const [stamp, setStamp] = useState('');
  /** Tags just stamped, shown before the League listing is read again. */
  const [stamped, setStamped] = useState<Record<string, string[]>>({});
  const stamping = useRef<Promise<unknown>>(Promise.resolve());
  const { rows: sourceRows, folders } = useMemo(() => libraryRows({ league: connected ? league : null, workspaces, downloaded }), [connected, league, workspaces, downloaded]);
  const allRows = useMemo(() => sourceRows.map((row) => (stamped[row.key] ? { ...row, tags: stamped[row.key] } : row)), [sourceRows, stamped]);
  const folderById = useMemo(() => new Map(folders.map((item) => [item.id, item])), [folders]);
  // A folder that is gone from the listing shows the top level, never an empty page.
  const folder = openedFolder && folderById.has(openedFolder) ? openedFolder : null;
  const folderName = (row: LibraryRow) => (row.folderId ? folderById.get(row.folderId)?.name ?? '' : 'My decks');
  const searching = Boolean(query.trim());
  // The page mirrors the League library; other downloaded lists appear on request or in a search.
  const others = connected ? allRows.filter((row) => row.downloaded).length : 0;
  const rows = useMemo(() => (connected && !showOthers && !searching ? allRows.filter((row) => !row.downloaded) : allRows), [allRows, connected, showOthers, searching]);
  const flat = view === 'all' || searching;
  const shownFolders: LibraryFolder[] = flat ? [] : folders.filter((item) => item.parentId === folder);
  const shownRows = useMemo(() => {
    const scope = flat ? rows : rows.filter((row) => row.folderId === folder);
    return sortRows(filterRows(scope, query, filters, folders), sort, direction, folderName);
    // folderName reads folderById, which changes with folders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flat, rows, folder, query, filters, folders, sort, direction]);
  const shownKeys = [...shownFolders.map((item) => folderKey(item.id)), ...shownRows.map((row) => row.key)];
  const shownOn = shownKeys.filter((key) => picked.has(key)).length;
  const allState = shownOn === 0 ? 'false' : shownOn === shownKeys.length ? 'true' : 'mixed';
  const pickedRows = rows.filter((row) => picked.has(row.key));
  const pickedFolders = folders.filter((item) => picked.has(folderKey(item.id)) && !item.pseudo);
  const what = [pickedRows.length ? plural(pickedRows.length, 'deck') : '', pickedFolders.length ? plural(pickedFolders.length, 'folder') : ''].filter(Boolean).join(' and ');
  const taggable = pickedRows.filter((row) => !row.downloaded);
  const tags = allTags(rows);
  const realFolder = folder && !folderById.get(folder)?.pseudo ? folder : null;

  const toggle = (key: string) => { setPicked((current) => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next; }); setMenu(null); };
  const toggleAll = () => setPicked((current) => { const next = new Set(current); for (const key of shownKeys) if (allState === 'true') next.delete(key); else next.add(key); return next; });
  const sortBy = (key: SortKey) => { if (key === sort) setDirection(direction === 'asc' ? 'desc' : 'asc'); else { setSort(key); setDirection(firstDirection(key)); } setMenu(null); };
  const setFilter = (key: keyof RowFilters, value: string) => setFilters((current) => ({ ...current, [key]: value }));
  const openFolder = (id: string | null) => { setFolder(id); setPicked(new Set()); setMenu(null); };

  async function act(work: () => Promise<ReactNode>, clear = true) {
    setBusy(true); setNotice(null);
    try { const text = await work(); setNotice({ tone: 'success', text }); if (clear) setPicked(new Set()); setMenu(null); await onChanged(); }
    catch (reason) { setNotice({ tone: 'error', text: reason instanceof Error ? reason.message : 'The League could not make this change.' }); await onChanged().catch(() => undefined); }
    finally { setBusy(false); }
  }

  /** Your deck opens in the editor, copied here first if needed; another player's opens to read. */
  async function open(row: LibraryRow) {
    if (busy) return;
    if (row.localId) return onOpenLocal(row.localId);
    if (row.downloaded) return onOpenDownloaded(row.downloaded);
    setBusy(true); setNotice(null);
    try {
      const report = await pullDecks({ leagueIds: [row.leagueId!] });
      const pulled = report.pulled[0];
      if (!pulled) throw new Error(report.skipped[0]?.reason ?? 'The deck could not be copied to this computer.');
      await onChanged(); await onOpenLocal(pulled.localDeckId);
    } catch (reason) { setNotice({ tone: 'error', text: reason instanceof Error ? reason.message : 'The deck could not be opened.' }); }
    finally { setBusy(false); }
  }

  const applyTag = (tag: string) => {
    const state = tagState(taggable, tag);
    const change = state === 'true' ? { add: [], remove: [tag] } : { add: [tag], remove: [] };
    return act(async () => {
      await tagDecks({ leagueIds: taggable.flatMap((row) => row.leagueId ? [row.leagueId] : []), localIds: taggable.flatMap((row) => !row.leagueId && row.localId ? [row.localId] : []), ...change });
      return `${state === 'true' ? 'Removed' : 'Added'} “${tag}” ${state === 'true' ? 'from' : 'on'} ${plural(taggable.length, 'deck')}.`;
    }, false);
  };

  function stampDeck(row: LibraryRow) {
    if (row.downloaded) { setNotice({ tone: 'warn', text: `${row.name} is not in your League library: it takes no tags.` }); return; }
    const on = row.tags.includes(stamp);
    const mark = (tags: string[]) => setStamped((current) => ({ ...current, [row.key]: tags }));
    const before = row.tags;
    setNotice(null);
    mark(on ? before.filter((tag) => tag !== stamp) : [...before, stamp]);
    // One save after the other, so quick clicks never cross.
    stamping.current = stamping.current.then(() => tagDecks({ leagueIds: row.leagueId ? [row.leagueId] : [], localIds: !row.leagueId && row.localId ? [row.localId] : [], add: on ? [] : [stamp], remove: on ? [stamp] : [] })).catch((reason: unknown) => {
      mark(before);
      setNotice({ tone: 'error', text: `${row.name} was not tagged: ${reason instanceof Error ? reason.message : 'the League did not confirm it.'}` });
    });
  }
  /** While stamping, a click anywhere on a deck stamps it instead of opening or ticking it. */
  const stampClick = (row: LibraryRow) => (stamp ? (event: MouseEvent) => { event.preventDefault(); event.stopPropagation(); stampDeck(row); } : undefined);
  /** A click anywhere on a deck opens it, except on its own controls. */
  const openClick = (event: MouseEvent, row: LibraryRow) => { if (!(event.target as HTMLElement).closest('button, input, a, label')) void open(row); };
  const openTitle = (row: LibraryRow) => (row.downloaded ? 'View this deck' : 'Open in the deck editor');
  const startStamp = (tag: string) => { setStamp(tag); setPicked(new Set()); setMenu(null); setNewName(''); setNotice(null); };
  async function endStamp() {
    setStamp('');
    await stamping.current;
    await onChanged().catch(() => undefined);
    setStamped({});
  }

  const moveTo = (target: string | null, label: string) => act(async () => {
    await moveDecksToFolder(pickedRows.flatMap((row) => row.leagueId ? [row.leagueId] : []), target, pickedFolders.map(({ id, name }) => ({ id, name })));
    return `${what} moved to ${label}.`;
  });

  const newFolder = (event: FormEvent, thenMove: boolean) => {
    event.preventDefault();
    const name = newName.trim();
    if (!name) return;
    void act(async () => {
      const created = await createDeckFolder(name, realFolder);
      setNewName('');
      if (thenMove) { await moveDecksToFolder(pickedRows.flatMap((row) => row.leagueId ? [row.leagueId] : []), created.id, pickedFolders.map(({ id, name: label }) => ({ id, name: label }))); return `${what} moved to the new folder ${name}.`; }
      return `Folder ${name} created.`;
    }, thenMove);
  };

  const remove = () => act(async () => {
    // The League first. A deck it keeps for another reason keeps its copy here too; without a
    // website sign-in (account key only) the copy here is deleted alone, and the page says so.
    const leagueIds = pickedRows.flatMap((row) => row.leagueId ? [row.leagueId] : []);
    const site = leagueIds.length || pickedFolders.length ? await deleteLeagueDecks(leagueIds, pickedFolders.map((item) => item.id)) : { deleted: [], refused: [] };
    const signIn = new Set(site.refused.filter((item) => item.signInRequired).map((item) => item.id));
    const keptOnLeague = new Set(site.refused.filter((item) => !item.signInRequired).map((item) => item.id));
    const locals = pickedRows.flatMap((row) => row.localId && !(row.leagueId && keptOnLeague.has(row.leagueId)) ? [row.localId] : []);
    const local = locals.length ? await deleteDeckWorkspaces(locals) : { deleted: [], refused: [] };
    setConfirming(false);
    const refused = [...local.refused, ...site.refused.filter((item) => !item.signInRequired)];
    const deletedHere = new Set(local.deleted.map((item) => item.id));
    const localOnly = pickedRows.filter((row) => row.leagueId && signIn.has(row.leagueId) && row.localId && deletedHere.has(row.localId));
    const notDeleted = pickedRows.filter((row) => row.leagueId && signIn.has(row.leagueId) && !row.localId);
    const kept = pickedRows.filter((row) => row.downloaded).length;
    if (refused.length) throw new Error(`Kept ${plural(refused.length, 'item')}: ${refused.map((item) => item.reason).join(' ')}`);
    if (localOnly.length || notDeleted.length) {
      setLocalOnlyWarning([
        localOnly.length ? `Deleted only on this computer: ${localOnly.map((row) => row.name).join(', ')}. The League copy is unchanged, because syncing with the League was not possible: you are not signed in on the League website (only an account key is connected).` : '',
        notDeleted.length ? `Not deleted: ${notDeleted.map((row) => row.name).join(', ')} ${notDeleted.length === 1 ? 'is' : 'are'} only on the League, which needs your website sign-in to delete a deck.` : '',
      ].filter(Boolean).join(' '));
    }
    return `${what} deleted${localOnly.length || notDeleted.length ? ' where possible' : ''}.${kept ? ` ${plural(kept, 'downloaded deck')} kept: open one to make your own copy.` : ''}`;
  });

  const pullable = rows.filter((row) => row.leagueId);
  // As the server pulls: any (or all) of the tags; a draft deck only when draft is asked for.
  const pullMatches = pullTags.includes(DRAFT_TAG)
    ? pullable.filter((row) => (pullAll ? pullTags.every((tag) => row.tags.includes(tag)) : pullTags.some((tag) => row.tags.includes(tag))))
    : tagSeries(pullable, pullTags, pullAll ? 'all' : 'any');
  const pull = () => act(async () => {
    const report = await pullDecks({ tags: pullTags, match: pullAll ? 'all' : 'any' });
    const skipped = report.skipped.length ? ` Skipped ${report.skipped.map((item) => `${item.name ?? item.id} (${item.reason})`).join(', ')}.` : '';
    return `${plural(report.pulled.length, 'deck')} copied to this computer.${skipped}`;
  }, false);

  const filterControl = (key: SortKey | 'here'): ReactNode => {
    if (key === 'format') return <FormatPicker<DeckFormat | ''> ariaLabel="Filter by format" allLabel="All" value={filters.format as DeckFormat | ''} onChange={(value) => setFilter('format', value)} />;
    if (key === 'colors') return <select aria-label="Filter by colour" value={filters.color} onChange={(e) => setFilter('color', e.target.value)}><option value="">Any</option>{['W', 'U', 'B', 'R', 'G', 'C'].map((color) => <option key={color} value={color}>{{ W: 'White', U: 'Blue', B: 'Black', R: 'Red', G: 'Green', C: 'Colorless' }[color]}</option>)}</select>;
    if (key === 'tags') return <select aria-label="Filter by tag" value={filters.tag} onChange={(e) => setFilter('tag', e.target.value)}><option value="">Any</option>{tags.map((tag) => <option key={tag} value={tag}>{tag}</option>)}</select>;
    if (key === 'folder') return <select aria-label="Filter by folder" value={filters.folder} onChange={(e) => setFilter('folder', e.target.value)}><option value="">All</option>{folders.map((item) => <option key={item.id} value={item.id}>{folderPath(folders, item.id).map((step) => step.name).join(' › ')}</option>)}</select>;
    if (key === 'here') return <select aria-label="Filter by place" value={filters.here} onChange={(e) => setFilter('here', e.target.value)}><option value="">Anywhere</option><option value="yes">On this computer</option><option value="no">League only</option></select>;
    return null;
  };
  const columns = COLUMNS.filter((column) => flat || column.key !== 'folder');
  const tileFilters: Array<[SortKey | 'here', string]> = [['format', 'Format'], ['colors', 'Colors'], ['tags', 'Tag'], ...(flat ? [['folder', 'Folder'] as [SortKey, string]] : []), ...(connected ? [['here', 'Place'] as ['here', string]] : [])];
  const path = folderPath(folders, folder);
  const empty = !shownRows.length && !shownFolders.length;

  return <section className="dl" aria-labelledby="dl-title">
    <header className="dl-head">
      <nav className="dl-crumbs" aria-label="Folder">
        {folder && !flat && <button type="button" className="dl-tool dl-back" onClick={() => openFolder(path.length > 1 ? path[path.length - 2].id : null)}><span aria-hidden="true">←</span> {path.length > 1 ? `Back to ${path[path.length - 2].name}` : 'Close folder'}</button>}
        <h2 id="dl-title">{folder && !flat ? <button type="button" className="dl-link" onClick={() => openFolder(null)}>My decks</button> : <>My decks {!loading && <small>{rows.length}</small>}</>}</h2>
        {!flat && path.map((step, index) => <span key={step.id}><span aria-hidden="true">›</span> {index === path.length - 1 ? <strong aria-current="location">{step.name}</strong> : <button type="button" className="dl-link" onClick={() => openFolder(step.id)}>{step.name}</button>}</span>)}
      </nav>
      <div className="dl-tools">
        <button type="button" className="dl-tool" onClick={onCreate}>＋ New deck</button>
        {connected && <div className="dl-anchor"><button type="button" className="dl-tool" aria-haspopup="dialog" aria-expanded={menu === 'folder'} onClick={() => setMenu(menu === 'folder' ? null : 'folder')}>New folder</button>
          {menu === 'folder' && <form className="dl-pop" onSubmit={(e) => newFolder(e, false)}><label>Folder name<input autoFocus value={newName} maxLength={80} onChange={(e) => setNewName(e.target.value)} /></label><button type="submit" className="dl-tool" disabled={busy || !newName.trim()}>Create{realFolder ? ` in ${folderById.get(realFolder)?.name}` : ''}</button></form>}
        </div>}
        {connected && <div className="dl-anchor"><button type="button" className="dl-tool" aria-haspopup="dialog" aria-expanded={menu === 'pull'} onClick={() => setMenu(menu === 'pull' ? null : 'pull')}>Pull from League ▾</button>
          {menu === 'pull' && <div className="dl-pop dl-pop-right" role="dialog" aria-label="Pull decks by tag">
            <span className="dl-pop-head">Copy to this computer every deck tagged</span>
            <div className="dl-chips" role="group" aria-label="Tags to pull">{tags.map((tag) => { const on = pullTags.includes(tag); return <button key={tag} type="button" aria-pressed={on} className={on ? tagClass(tag) : 'deck-tag deck-tag-off'} onClick={() => setPullTags(on ? pullTags.filter((item) => item !== tag) : [...pullTags, tag])}>{on ? '✓' : '＋'} {tag}</button>; })}</div>
            <label className="dl-check"><input type="checkbox" checked={pullAll} onChange={(e) => setPullAll(e.target.checked)} /> Only decks with all of these tags</label>
            <small>Draft decks come only when you tick draft. A deck changed here and not sent to the League is skipped, never overwritten.</small>
            <button type="button" className="dl-primary" disabled={busy || !pullTags.length} onClick={() => void pull()}>Pull {plural(pullMatches.length, 'deck')}</button>
          </div>}
        </div>}
        <div className="dl-anchor"><button type="button" className="dl-tool" aria-haspopup="dialog" aria-expanded={menu === 'stamp'} aria-pressed={Boolean(stamp)} onClick={() => (stamp ? void endStamp() : setMenu(menu === 'stamp' ? null : 'stamp'))}>{stamp ? 'Stop stamping' : 'Tag stamp ▾'}</button>
          {menu === 'stamp' && <div className="dl-pop dl-pop-right" role="dialog" aria-label="Choose the tag to stamp">
            <span className="dl-pop-head">Choose a tag, then click the decks</span>
            <div className="dl-chips">{tags.map((tag) => <button key={tag} type="button" className={tagClass(tag)} onClick={() => startStamp(tag)}>{tag}</button>)}</div>
            <form className="dl-new" onSubmit={(e) => { e.preventDefault(); const tag = newName.trim().toLowerCase(); if (tag) startStamp(tag); }}><input value={newName} maxLength={64} placeholder="New tag…" aria-label="New tag to stamp" onChange={(e) => setNewName(e.target.value)} /><button type="submit" className="dl-tool" disabled={!newName.trim()}>Use</button></form>
          </div>}
        </div>
        {layout === 'tiles' && <div className="dl-anchor"><button type="button" className="dl-tool dl-sort" aria-haspopup="menu" aria-expanded={menu === 'sort'} onClick={() => setMenu(menu === 'sort' ? null : 'sort')}><span>Sort</span> <strong>{COLUMNS.find((column) => column.key === sort)?.long}</strong> {direction === 'asc' ? '▲' : '▼'}</button>
          {menu === 'sort' && <div className="dl-pop dl-pop-right" role="menu">{columns.map((column) => <button key={column.key} type="button" role="menuitemradio" aria-checked={column.key === sort} className="dl-item" onClick={() => sortBy(column.key)}><span className="dl-mark" aria-hidden="true">{column.key === sort ? '✓' : ''}</span>{column.long}<small>{column.key === sort ? 'again to reverse' : firstDirection(column.key) === 'asc' ? 'A → Z' : 'highest first'}</small></button>)}</div>}
        </div>}
        <Segmented ariaLabel="View" value={view} onChange={(value) => { setView(value); setPicked(new Set()); if (value === 'folders' && sort === 'folder') setSort('updated'); }} options={[{ value: 'folders', label: 'Folders' }, { value: 'all', label: 'All decks' }]} />
        <Segmented ariaLabel="Layout" value={layout} onChange={(value) => { setLayout(value); setMenu(null); }} options={[{ value: 'tiles', label: 'Tiles' }, { value: 'list', label: 'List' }]} />
      </div>
    </header>
    <label className="dl-search"><span aria-hidden="true">⌕</span><input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search decks, tags, key cards…" aria-label="Search your decks" /></label>
    {!connected && !loading && <Notice>Connect your League account to see your League decks, their folders, ratings and key cards. Until then, the decks on this computer are filed by format.</Notice>}
    {leagueError && <Notice tone="error">{leagueError}</Notice>}
    {loading ? <div className="dl-loading" role="status"><span className="dl-spinner" aria-hidden="true" />Loading your League decks…</div> : <>
    {layout === 'tiles' && <div className="dl-filters" role="group" aria-label="Filters">{tileFilters.map(([key, label]) => <label key={key}>{label}{filterControl(key)}</label>)}</div>}

    {stamp ? <div className="dl-bar on dl-stamp-bar" role="status"><span>Stamping</span> <TagChip tag={stamp} /> <span className="dl-bar-hint">Click a deck to add this tag, click again to remove it.</span><button type="button" className="dl-clear" onClick={() => void endStamp()}>Done</button></div> : <div className={`dl-bar${picked.size ? ' on' : ''}`}>
      <Tick state={allState} label="Select every deck and folder shown" onChange={toggleAll} disabled={!shownKeys.length} />
      {!picked.size ? <span className="dl-bar-hint">Tick decks or folders, then tag, move or delete them together. Click a deck to open it.</span> : <>
        <strong>{what} selected</strong>
        <div className="dl-anchor"><button type="button" className="dl-bar-btn dl-bar-menu" aria-haspopup="menu" aria-expanded={menu === 'tags'} disabled={busy || !taggable.length} onClick={() => setMenu(menu === 'tags' ? null : 'tags')}>Tags ▾</button>
          {menu === 'tags' && <div className="dl-pop" role="menu" aria-label={`Tag ${what}`}>
            <span className="dl-pop-head">Tag {plural(taggable.length, 'deck')}</span>
            {tags.map((tag) => { const state = tagState(taggable, tag); const count = taggable.filter((row) => row.tags.includes(tag)).length; return <button key={tag} type="button" role="menuitemcheckbox" aria-checked={state} className="dl-item" disabled={busy} onClick={() => void applyTag(tag)}><span className="dl-tick" aria-hidden="true"><span>{state === 'true' ? '✓' : state === 'mixed' ? '–' : ''}</span></span><TagChip tag={tag} /><small>{state === 'mixed' ? `${count} of ${taggable.length}` : tag === DRAFT_TAG ? 'left out of tag series' : ''}</small></button>; })}
            <form className="dl-new" onSubmit={(e) => { e.preventDefault(); const tag = newName.trim().toLowerCase(); if (tag) { setNewName(''); void applyTag(tag); } }}><input value={newName} maxLength={64} placeholder="New tag…" aria-label="New tag" onChange={(e) => setNewName(e.target.value)} /><button type="submit" className="dl-tool" disabled={busy || !newName.trim()}>Add</button></form>
            {taggable.length < pickedRows.length && <small className="dl-pop-note">Downloaded decks of other players take no tags.</small>}
          </div>}
        </div>
        <div className="dl-anchor"><button type="button" className="dl-bar-btn dl-bar-menu" aria-haspopup="menu" aria-expanded={menu === 'move'} disabled={busy || !connected || (!pickedFolders.length && !pickedRows.some((row) => row.leagueId))} title={connected ? undefined : 'Folders live on the League: connect your account'} onClick={() => setMenu(menu === 'move' ? null : 'move')}>Move to ▾</button>
          {menu === 'move' && <div className="dl-pop dl-pop-move" role="menu" aria-label="Move to">
            <span className="dl-pop-head">Move to</span>
            <button type="button" role="menuitem" className="dl-item" disabled={busy || folder === null} onClick={() => void moveTo(null, 'My decks')}>Top of My decks{folder === null && <small>here</small>}</button>
            {folders.filter((item) => !item.pseudo && !pickedFolders.some((own) => own.id === item.id)).map((item) => <button key={item.id} type="button" role="menuitem" className="dl-item" style={{ paddingLeft: `${8 + 14 * (folderPath(folders, item.id).length)}px` }} disabled={busy || item.id === folder} onClick={() => void moveTo(item.id, item.name)}><FolderIcon />{item.name}{item.id === folder && <small>here</small>}</button>)}
            <form className="dl-new" onSubmit={(e) => newFolder(e, true)}><input value={newName} maxLength={80} placeholder="New folder…" aria-label="New folder name" onChange={(e) => setNewName(e.target.value)} /><button type="submit" className="dl-tool" disabled={busy || !newName.trim()}>Move</button></form>
            {pickedRows.some((row) => !row.leagueId) && <small className="dl-pop-note">Decks only on this computer cannot be filed: sync them to the League first.</small>}
          </div>}
        </div>
        <button type="button" className="dl-bar-btn" disabled={busy} onClick={() => { setConfirming(true); setMenu(null); }}>Delete</button>
        <button type="button" className="dl-clear" onClick={() => { setPicked(new Set()); setMenu(null); }}>Clear selection</button>
      </>}
    </div>}

    {confirming && <ConfirmPanel title={`Delete ${what}?`} confirmLabel="Delete" busyLabel="Deleting…" busy={busy} onConfirm={() => void remove()} onCancel={() => setConfirming(false)}>
      <ul>{[...pickedFolders.map((item) => item.name), ...pickedRows.map((row) => row.name)].map((name, index) => <li key={`${name}-${index}`}>{name}</li>)}</ul>
      <p>The deck is deleted on the League and on this computer. Without your League website sign-in, only the copy on this computer is deleted. A copy an agent or an unfinished tournament still uses stays on this computer. A published deck stays in match history. A deleted folder never deletes its decks: they move up one level.</p>
    </ConfirmPanel>}
    {notice && <Notice tone={notice.tone} onDismiss={() => setNotice(null)}>{notice.text}</Notice>}
    {localOnlyWarning && <Notice tone="warn" onDismiss={() => setLocalOnlyWarning('')}>{localOnlyWarning}</Notice>}

    {shownFolders.length > 0 && <ul className="dl-folders">{shownFolders.map((item) => {
      const inside = rows.filter((row) => row.folderId === item.id).length;
      const key = folderKey(item.id);
      return <li key={item.id} className={picked.has(key) ? 'sel' : ''}>
        <Tick state={picked.has(key) ? 'true' : 'false'} label={`Select folder ${item.name}`} onChange={() => toggle(key)} disabled={item.pseudo} />
        <button type="button" className="dl-folder-open" onClick={() => openFolder(item.id)} aria-label={`Open folder ${item.name}, ${plural(inside, 'deck')}`}><FolderIcon /><strong>{item.name}</strong><small>{plural(inside, 'deck')}</small></button>
      </li>;
    })}</ul>}

    {empty && <EmptyState icon="◇" title={rows.length ? 'No deck here' : 'Start with an idea'} action={rows.length ? undefined : <button className="primary-action" type="button" onClick={onCreate}>Create my first deck</button>}>
      {rows.length ? 'Change the search or the filters, or open another folder.' : 'Create a blank deck, or pull your decks from the League.'}
    </EmptyState>}

    {layout === 'tiles' && shownRows.length > 0 && <ul className="dl-tiles">{shownRows.map((row) => {
      const on = stamp ? row.tags.includes(stamp) : picked.has(row.key);
      return <li key={row.key} className={`${on ? 'sel' : ''}${stamp ? ' stamping' : ''}`} onClickCapture={stampClick(row)} onClick={(event) => openClick(event, row)}>
        <Tick state={on ? 'true' : 'false'} label={stamp ? `Stamp ${row.name}` : `Select ${row.name}`} onChange={() => toggle(row.key)} />
        <KeyCardFan row={row} />
        <div className="dl-info">
          <div className="dl-title"><button type="button" className="dl-name" onClick={() => void open(row)} title={openTitle(row)}>{row.name}</button>
            <span className="dl-rating" title={row.rating == null ? 'No official game yet' : `League rating: mu − 3 sigma, from ${plural(row.ratingGames, 'official game')}`}>Rating <strong>{rating(row)}</strong></span></div>
          <div className="dl-meta">
            {flat && row.folderId !== null && <span className="dl-muted"><FolderIcon />{folderName(row)}</span>}
            <span>{formatLabel(row.format)}</span>
            <ManaColors colors={row.colors} />
            <DeckPlaybookBadge playbook={row.playbook} />
            <span><strong>{row.main ?? '—'}</strong> main · <strong>{row.side ?? '—'}</strong> side</span>
            <span className="dl-muted">{date(row.updatedAt)}</span>
            {connected && <span className={row.here ? 'dl-here' : 'dl-muted'}>{row.downloaded ? 'Downloaded' : row.here ? row.localChanged ? 'Here · changed' : 'On this computer' : 'League only'}</span>}
          </div>
          {row.tags.length > 0 && <div className="dl-chips">{row.tags.map((tag) => <TagChip key={tag} tag={tag} />)}</div>}
        </div>
      </li>;
    })}</ul>}

    {layout === 'list' && (shownRows.length > 0 || Object.values(filters).some(Boolean)) && <div className="dl-scroll"><table className="dl-table">
      <thead>
        <tr><th className="dl-col-tick"><span className="sr-only">Select</span></th>{columns.map((column) => <th key={column.key} aria-sort={column.key === sort ? (direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button type="button" className={column.key === sort ? 'on' : ''} onClick={() => sortBy(column.key)}>{column.label} <span aria-hidden="true">{column.key === sort ? (direction === 'asc' ? '▲' : '▼') : ''}</span></button></th>)}</tr>
        <tr className="dl-filter-row"><td />{columns.map((column) => <td key={column.key}>{filterControl(column.key)}</td>)}</tr>
      </thead>
      <tbody>{shownRows.map((row) => {
        const on = stamp ? row.tags.includes(stamp) : picked.has(row.key);
        return <tr key={row.key} className={`${on ? 'sel' : ''}${stamp ? ' stamping' : ''}`} onClickCapture={stampClick(row)} onClick={(event) => openClick(event, row)}>
          <td className="dl-col-tick"><Tick state={on ? 'true' : 'false'} label={stamp ? `Stamp ${row.name}` : `Select ${row.name}`} onChange={() => toggle(row.key)} /></td>
          <td className="dl-cell-name"><button type="button" className="dl-name" onClick={() => void open(row)} title={openTitle(row)}>{row.name}</button>{connected && !row.here && <small className="dl-muted"> · League only</small>}</td>
          {flat && <td className="dl-muted">{folderName(row)}</td>}
          <td>{formatLabel(row.format)}</td>
          <td><ManaColors colors={row.colors} /></td>
          <td>{row.main ?? '—'}</td>
          <td>{row.side ?? '—'}</td>
          <td><strong>{rating(row)}</strong></td>
          <td className="dl-muted">{date(row.updatedAt)}</td>
          <td><span className="dl-chips">{row.tags.map((tag) => <TagChip key={tag} tag={tag} />)}</span></td>
        </tr>;
      })}</tbody>
    </table></div>}
    {others > 0 && !searching && folder === null && <p className="dl-others dl-muted">{plural(others, 'downloaded deck')} not in your League library. <button type="button" className="dl-link" aria-pressed={showOthers} onClick={() => { setShowOthers(!showOthers); setPicked(new Set()); }}>{showOthers ? 'Hide' : 'Show'}</button></p>}
    </>}
  </section>;
}

function FolderIcon() {
  return <svg className="dl-folder-icon" aria-hidden="true" width="16" height="16" viewBox="0 0 24 24"><path d="M3 6h7l2 2h9v11H3z" /></svg>;
}
