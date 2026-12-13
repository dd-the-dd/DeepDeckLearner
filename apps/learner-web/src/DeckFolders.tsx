import { useMemo, useState, type FormEvent } from 'react';

import AsyncActionButton from './AsyncActionButton';
import { DeckPlaybookBadge, DeckPlaybookPanel } from './DeckPlaybookStatus';
import { DeckArtwork, ManaColors } from './DeckVisuals';
import { correctDeckFolders, type DeckDeleteResult, type SiteDraftDeletion, type DeckFolderCard, type DeckFolderCorrection, type DeckFolderGroup, type DeckSummary } from './api';
import { FORMAT_LABELS, folderIndex, publishDeckFolders, useDeckFolders, type DeckFormat } from './deck-search';
import './deck-folders.css';

type Selection = { kind: 'group' | 'deck'; id: string } | null;
type Folder = { group: DeckFolderGroup | null; decks: DeckSummary[] };

const FORMATS: DeckFormat[] = ['legacy', 'commander'];
const COLLAPSED_KEY = 'deepdeck.deckFolders.collapsedFormats';
const isLocal = (deckId: string) => deckId.startsWith('localdeck-');
function loadCollapsed(): Set<string> {
  try { const saved: unknown = JSON.parse(window.localStorage.getItem(COLLAPSED_KEY) ?? '[]'); return new Set(Array.isArray(saved) ? saved.filter((item): item is string => typeof item === 'string') : []); }
  catch { return new Set(); }
}

/** Fix a deck, or a whole family of variants, saved under the wrong format. */
function FormatChange({ deckIds, current, label, saving, onChange }: { deckIds: string[]; current: DeckFormat; label: string; saving: boolean; onChange: (deckIds: string[], format: DeckFormat) => Promise<void> }) {
  const [format, setFormat] = useState<DeckFormat>(current);
  return <div className="deck-folder-correct deck-folder-format-change">
    <label>{label}<select value={format} onChange={(event) => setFormat(event.target.value as DeckFormat)}>{FORMATS.map((item) => <option key={item} value={item}>{FORMAT_LABELS[item]}</option>)}</select></label>
    <button type="button" className="secondary-action" disabled={saving || format === current} onClick={() => void onChange(deckIds, format)}>Change format</button>
  </div>;
}

function CardList({ cards, sign = '', label }: { cards: DeckFolderCard[]; sign?: string; label: string }) {
  if (!cards.length) return null;
  return <ul className="deck-folder-cards" aria-label={label}>{cards.map((card) => <li key={card.name}><b>{sign}{card.quantity}</b> {card.name}</li>)}</ul>;
}

const diffLabel = (added: number, removed: number) => [added ? `+${added}` : '', removed ? `−${removed}` : ''].filter(Boolean).join(' / ') || 'core list';

/** The Decks page library: Format › Common deck › Variant, inspired by Moxfield folders.
 * Grouping comes from the server; the player can rename, move and split. */
export default function DeckFolderBrowser({ decks, busyId, onOpen, onDelete, onCreate, onChangeFormat, linkedIds, siteSyncAvailable = false }: {
  decks: DeckSummary[]; busyId: string;
  onOpen: (deck: DeckSummary) => void; onCreate: (format: DeckFormat) => void;
  /** Delete local decks once the player confirmed; the server reports the decks it refused. */
  onDelete: (deckIds: string[], options?: { deleteSiteDrafts?: boolean }) => Promise<DeckDeleteResult>;
  onChangeFormat?: (deckIds: string[], format: DeckFormat) => Promise<void>;
  /** Local decks linked to a League site deck. */
  linkedIds?: Set<string>;
  /** Deck sync can reach the League (API key or website session): offers deleting site drafts too. */
  siteSyncAvailable?: boolean;
}) {
  const revision = useMemo(() => decks.map((deck) => `${deck.id}:${deck.version}`).sort().join('|'), [decks]);
  const folders = useDeckFolders(revision);
  const index = useMemo(() => folderIndex(folders), [folders]);
  const [query, setQuery] = useState('');
  const [closed, setClosedState] = useState<Set<string>>(loadCollapsed);
  const setClosed = (update: (current: Set<string>) => Set<string>) => setClosedState((current) => {
    const next = update(current);
    try { window.localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...next])); } catch { /* storage is optional */ }
    return next;
  });
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const [selection, setSelection] = useState<Selection>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState<DeckSummary[] | null>(null);

  const tree = useMemo(() => {
    const text = query.trim().toLowerCase();
    const byId = new Map(decks.map((deck) => [deck.id, deck]));
    const matches = (deck: DeckSummary) => !text || deck.name.toLowerCase().includes(text) || (index.cardsOf.get(deck.id) ?? []).some((card) => card.includes(text));
    return FORMATS.map((format) => {
      const inFormat = decks.filter((deck) => deck.format === format);
      const folderList: Folder[] = [];
      const seen = new Set<string>();
      for (const group of folders?.formats.find((item) => item.format === format)?.groups ?? []) {
        const members = group.deckIds.map((id) => byId.get(id)).filter((deck): deck is DeckSummary => Boolean(deck));
        members.forEach((deck) => seen.add(deck.id));
        if (!members.length) continue;
        const groupHit = Boolean(text) && group.name.toLowerCase().includes(text);
        const shown = groupHit ? members : members.filter(matches);
        if (shown.length) folderList.push({ group: members.length > 1 ? group : null, decks: shown });
      }
      for (const deck of inFormat) if (!seen.has(deck.id) && matches(deck)) folderList.push({ group: null, decks: [deck] });
      return { format, total: inFormat.length, folders: folderList };
    });
  }, [decks, folders, index, query]);

  const groups = useMemo(() => new Map(folders?.formats.flatMap((item) => item.groups.map((group) => [group.id, group] as const)) ?? []), [folders]);
  // Nothing chosen yet (or the choice disappeared): show the first deck of the tree.
  const firstDeck = tree.flatMap((item) => item.folders.flatMap((folder) => folder.decks))[0];
  const current: Selection = selection && (selection.kind === 'group' ? groups.has(selection.id) : decks.some((deck) => deck.id === selection.id))
    ? selection : firstDeck ? { kind: 'deck', id: firstDeck.id } : null;
  const selectedGroup = current?.kind === 'group' ? groups.get(current.id) : current ? index.groupOf.get(current.id) : undefined;
  const selectedDeck = current?.kind === 'deck' ? decks.find((deck) => deck.id === current.id) : undefined;
  const toggle = (set: Set<string>, id: string) => { const next = new Set(set); if (next.has(id)) next.delete(id); else next.add(id); return next; };

  const pickBox = (deck: DeckSummary) => selecting && isLocal(deck.id) ? <input type="checkbox" className="deck-folder-pick" aria-label={`Select ${deck.name}`} checked={picked.has(deck.id)} onChange={() => setPicked((current) => toggle(current, deck.id))} /> : null;
  const pickedDecks = decks.filter((deck) => picked.has(deck.id));

  async function correct(correction: DeckFolderCorrection) {
    setSaving(true); setError('');
    try { publishDeckFolders(await correctDeckFolders(correction)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The deck folders could not be updated.'); }
    finally { setSaving(false); }
  }

  return <div className="deck-folders">
    <nav className="deck-folders-tree" aria-label="Deck folders">
      <input className="deck-folders-search" aria-label="Search decks or cards" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search a deck, a group or a card…" />
      <div className="deck-folder-select-bar">
        <button type="button" className="secondary-action" aria-pressed={selecting} onClick={() => { setSelecting((value) => !value); setPicked(new Set()); }}>{selecting ? 'Done selecting' : 'Select decks'}</button>
        {selecting && <><small>{picked.size} selected</small><button type="button" className="delete-workspace" disabled={!picked.size || busyId === 'delete'} onClick={() => setConfirming(pickedDecks)}>Delete selected</button></>}
      </div>
      {tree.map(({ format, total, folders: items }) => {
        const formatOpen = !closed.has(format);
        return <section key={format} className="deck-folder-format">
          <div className="deck-folder-row format">
            <button type="button" className="deck-folder-format-toggle" aria-expanded={formatOpen} title={`${formatOpen ? 'Collapse' : 'Expand'} ${FORMAT_LABELS[format]}`} onClick={() => setClosed((current) => toggle(current, format))}><span className="chevron" aria-hidden="true">{formatOpen ? '▾' : '▸'}</span>{FORMAT_LABELS[format]}<small>{total} deck{total === 1 ? '' : 's'}</small></button>
            <button type="button" className="deck-folder-new" onClick={() => onCreate(format)}>＋ New {FORMAT_LABELS[format]} deck</button>
          </div>
          {formatOpen && <ul className="deck-folder-list">
            {items.map(({ group, decks: members }) => group ? <li key={group.id}>
              <div className={`deck-folder-row group ${current?.kind === 'group' && current.id === group.id ? 'selected' : ''}`}>
                <button type="button" className="deck-folder-toggle" aria-label={`${opened.has(group.id) || query ? 'Collapse' : 'Expand'} ${group.name}`} aria-expanded={opened.has(group.id) || Boolean(query)} onClick={() => setOpened((current) => toggle(current, group.id))}>{opened.has(group.id) || query ? '▾' : '▸'}</button>
                <button type="button" className="deck-folder-name" onClick={() => { setSelection({ kind: 'group', id: group.id }); setOpened((current) => new Set(current).add(group.id)); }}>📁 {group.name}<small>{group.deckIds.length} variants</small></button>
              </div>
              {(opened.has(group.id) || query) && <ul className="deck-folder-list nested">{members.map((deck) => {
                const variant = group.variants.find((item) => item.deckId === deck.id);
                return <li key={deck.id}>{pickBox(deck)}<button type="button" className={`deck-folder-row deck ${current?.kind === 'deck' && current.id === deck.id ? 'selected' : ''}`} onClick={() => setSelection({ kind: 'deck', id: deck.id })}>{deck.name}<ManaColors colors={deck.colors ?? []} /><DeckPlaybookBadge playbook={deck.playbook} /><small>{variant ? diffLabel(variant.addedCount, variant.removedCount) : ''}</small></button></li>;
              })}</ul>}
            </li> : members.map((deck) => <li key={deck.id}>{pickBox(deck)}<button type="button" className={`deck-folder-row deck single ${current?.kind === 'deck' && current.id === deck.id ? 'selected' : ''}`} onClick={() => setSelection({ kind: 'deck', id: deck.id })}>{deck.name}<ManaColors colors={deck.colors ?? []} /><DeckPlaybookBadge playbook={deck.playbook} /><small>{deck.playableCardCount} cards</small></button></li>))}
            {!items.length && <li className="deck-folder-empty">{query ? 'No match in this format.' : `No ${FORMAT_LABELS[format]} deck yet.`}</li>}
          </ul>}
        </section>;
      })}
    </nav>
    <section className="deck-folder-detail" aria-live="polite">
      {error && <p className="inline-error" role="alert">{error}</p>}
      {confirming && <DeleteDecksDialog decks={confirming} linkedIds={linkedIds} siteSyncAvailable={siteSyncAvailable} onCancel={() => setConfirming(null)} onDelete={onDelete} onDone={(deleted) => { setPicked((current) => new Set([...current].filter((id) => !deleted.includes(id)))); }} />}
      {current?.kind === 'group' && selectedGroup && <GroupDetail key={selectedGroup.id} group={selectedGroup} saving={saving || busyId === 'format'} onChangeFormat={onChangeFormat && selectedGroup.deckIds.every(isLocal) ? onChangeFormat : undefined} onRename={(name) => void correct({ action: 'rename', groupId: selectedGroup.id, name })} onSelect={(id) => setSelection({ kind: 'deck', id })} />}
      {selectedDeck && <DeckDetail key={selectedDeck.id} deck={selectedDeck} group={selectedGroup && selectedGroup.deckIds.length > 1 ? selectedGroup : undefined} manual={Boolean(selectedGroup?.manual)}
        cards={selectedGroup?.variants.find((item) => item.deckId === selectedDeck.id)?.cards ?? []}
        moveTargets={[...groups.values()].filter((group) => group.format === selectedDeck.format && !group.deckIds.includes(selectedDeck.id))}
        busy={busyId === selectedDeck.id} saving={saving || busyId === 'format'} onChangeFormat={onChangeFormat && isLocal(selectedDeck.id) ? onChangeFormat : undefined} onOpen={() => onOpen(selectedDeck)} onDelete={() => setConfirming([selectedDeck])} onCorrect={(correction) => void correct(correction)} onGroup={(id) => setSelection({ kind: 'group', id })} />}
      {!current && <div className="dd-empty"><h3>Your decks, by family</h3><p>Lists that share most of their cards are filed together as one common deck. Open a folder to see the core and how each variant differs.</p></div>}
    </section>
  </div>;
}

function GroupDetail({ group, saving, onRename, onSelect, onChangeFormat }: { group: DeckFolderGroup; saving: boolean; onRename: (name: string) => void; onSelect: (deckId: string) => void; onChangeFormat?: (deckIds: string[], format: DeckFormat) => Promise<void> }) {
  const [name, setName] = useState(group.name);
  function submit(event: FormEvent) { event.preventDefault(); if (name.trim() && name.trim() !== group.name) onRename(name.trim()); }
  return <article className="deck-folder-panel">
    <span className="section-kicker">{FORMAT_LABELS[group.format]} · common deck · {group.deckIds.length} variants</span>
    <form className="deck-folder-rename" onSubmit={submit}><input aria-label="Group name" value={name} maxLength={120} onChange={(event) => setName(event.target.value)} /><button type="submit" disabled={saving || !name.trim() || name.trim() === group.name}>Rename</button></form>
    <h3>Variants</h3>
    <ul className="deck-folder-variants">{group.variants.map((variant) => <li key={variant.deckId}><button type="button" onClick={() => onSelect(variant.deckId)}><strong>{variant.name}</strong><small>{diffLabel(variant.addedCount, variant.removedCount)} vs core</small></button></li>)}</ul>
    <h3>Core · {group.coreCount} cards</h3>
    <p className="muted">The cards every variant plays, at the fewest copies any of them has.</p>
    {onChangeFormat && <FormatChange deckIds={group.deckIds} current={group.format} label="Move this group to format" saving={saving} onChange={onChangeFormat} />}
    <CardList cards={group.core} label="Core list" />
  </article>;
}

function DeckDetail({ deck, group, manual, cards, moveTargets, busy, saving, onOpen, onDelete, onCorrect, onGroup, onChangeFormat }: {
  deck: DeckSummary; group?: DeckFolderGroup; manual: boolean; cards: DeckFolderCard[]; moveTargets: DeckFolderGroup[]; busy: boolean; saving: boolean;
  onChangeFormat?: (deckIds: string[], format: DeckFormat) => Promise<void>;
  onOpen: () => void; onDelete: () => void; onCorrect: (correction: DeckFolderCorrection) => void; onGroup: (groupId: string) => void;
}) {
  const [showFull, setShowFull] = useState(!group);
  const [target, setTarget] = useState('');
  const variant = group?.variants.find((item) => item.deckId === deck.id);
  const label = (item: DeckFolderGroup) => item.deckIds.length > 1 ? `${item.name} (${item.deckIds.length})` : item.name;
  return <article className="deck-folder-panel">
    <div className="deck-folder-head"><DeckArtwork deck={deck} className="deck-folder-cover" /><div>
      <span className="section-kicker">{FORMAT_LABELS[deck.format as DeckFormat] ?? 'Magic'}{group ? <> · variant of <button type="button" className="link-button" onClick={() => onGroup(group.id)}>{group.name}</button></> : ''}</span>
      <h3>{deck.name}</h3><ManaColors colors={deck.colors ?? []} /><small>{deck.creator ? `by ${deck.creator} · ` : ''}{deck.playableCardCount} cards · version {deck.version}</small>
    </div></div>
    <div className="deck-folder-actions">
      <AsyncActionButton className="secondary-action" loading={busy} loadingLabel="Opening…" onClick={onOpen}>Open deck</AsyncActionButton>
      {deck.id.startsWith('localdeck-') && <button type="button" className="delete-workspace" onClick={onDelete}>Delete local copy</button>}
    </div>
    {variant && group && <>
      <h4>Changes from the core ({group.coreCount} cards)</h4>
      {variant.addedCount || variant.removedCount ? <><CardList cards={variant.added} sign="+" label="Added to the core" /><CardList cards={variant.removed} sign="−" label="Removed from the core" /></> : <p className="muted">This variant is exactly the core list.</p>}
      <button type="button" className="link-button" aria-expanded={showFull} onClick={() => setShowFull((value) => !value)}>{showFull ? 'Hide the full list' : 'Show the full list'}</button>
    </>}
    <DeckPlaybookPanel deckId={deck.id} format={deck.format} />
    {showFull && <CardList cards={cards} label="Full main deck" />}
    <div className="deck-folder-correct">
      <label>Move to group<select value={target} onChange={(event) => setTarget(event.target.value)}><option value="">Choose a group…</option>{moveTargets.map((item) => <option key={item.id} value={item.id}>{label(item)}</option>)}</select></label>
      <button type="button" className="secondary-action" disabled={!target || saving} onClick={() => onCorrect({ action: 'move', deckId: deck.id, groupId: target })}>Move</button>
      {group && <button type="button" className="secondary-action" disabled={saving} onClick={() => onCorrect({ action: 'split', deckId: deck.id })}>Split into its own group</button>}
      {manual && <button type="button" className="secondary-action" disabled={saving} onClick={() => onCorrect({ action: 'reset', deckId: deck.id })}>Regroup automatically</button>}
    </div>
    {onChangeFormat && <FormatChange deckIds={[deck.id]} current={deck.format as DeckFormat} label="Deck format" saving={saving} onChange={onChangeFormat} />}
  </article>;
}

const siteOutcome: Record<SiteDraftDeletion['status'], string> = {
  deleted: 'site draft deleted', kept: 'site draft kept', failed: 'site draft not deleted', notLinked: 'not linked to a site draft',
};

/** Confirms the deletion of one or several local decks and reports what the server refused (a deck an
 * agent masters or an unfinished competition uses). Deleting the linked League site drafts too is an
 * explicit, unchecked-by-default choice; each deck then reports what happened to its site draft. */
function DeleteDecksDialog({ decks, linkedIds, siteSyncAvailable, onCancel, onDelete, onDone }: {
  decks: DeckSummary[]; linkedIds?: Set<string>; siteSyncAvailable?: boolean; onCancel: () => void;
  onDelete: (deckIds: string[], options?: { deleteSiteDrafts?: boolean }) => Promise<DeckDeleteResult>; onDone: (deletedIds: string[]) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [deleteSiteDrafts, setDeleteSiteDrafts] = useState(false);
  const [result, setResult] = useState<DeckDeleteResult | null>(null);
  const [error, setError] = useState('');
  const names = new Map(decks.map((deck) => [deck.id, deck.name]));
  const linked = decks.filter((deck) => linkedIds?.has(deck.id));
  async function confirm() {
    setBusy(true); setError('');
    try { const value = await onDelete(decks.map((deck) => deck.id), { deleteSiteDrafts: deleteSiteDrafts && linked.length > 0 && Boolean(siteSyncAvailable) }); setResult(value); onDone(value.deleted.map((item) => item.id)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The decks could not be deleted.'); }
    finally { setBusy(false); }
  }
  return <section className="deck-delete-dialog" role="alertdialog" aria-label="Delete decks">
    {!result ? <>
      <strong>Delete {decks.length === 1 ? 'this local deck' : `${decks.length} local decks`}?</strong>
      <ul>{decks.map((deck) => <li key={deck.id}>{deck.name}{linkedIds?.has(deck.id) ? <small> · linked to a League site deck</small> : null}</li>)}</ul>
      {linked.length > 0 && (siteSyncAvailable ? <>
        <label className="deck-delete-site"><input type="checkbox" checked={deleteSiteDrafts} onChange={(event) => setDeleteSiteDrafts(event.target.checked)} /> Also delete the draft on the League site</label>
        <p className="muted">{deleteSiteDrafts ? 'After each local deck is deleted, its site draft is deleted too. A published deck stays published on the League: its site draft is kept, because League matches play from it.' : 'The League site draft is kept unless you tick this box.'}</p>
      </> : <p className="muted">The copy on the League site is kept. Connect your League account to delete site drafts from here.</p>)}
      <p className="muted">A deck an agent masters, or one an unfinished competition uses, is kept and listed below.</p>
      <div className="deck-folder-actions">
        <AsyncActionButton type="button" className="primary-action" loading={busy} loadingLabel="Deleting…" onClick={() => void confirm()}>Delete</AsyncActionButton>
        <button type="button" className="secondary-action" disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
    </> : <>
      <strong>{result.deleted.length} deck{result.deleted.length === 1 ? '' : 's'} deleted</strong>
      {result.deleted.some((item) => item.site) && <ul className="deck-delete-site-report">{result.deleted.filter((item) => item.site).map((item) => <li key={item.id}>{names.get(item.id) ?? item.name}: {siteOutcome[item.site!.status]}{item.site!.reason && item.site!.status !== 'notLinked' ? ` (${item.site!.reason})` : ''}</li>)}</ul>}
      {result.refused.length > 0 && <ul>{result.refused.map((item) => <li key={item.id}>{names.get(item.id) ?? item.id} kept: {item.reason}</li>)}</ul>}
      <button type="button" className="secondary-action" onClick={onCancel}>Close</button>
    </>}
    {error && <p className="inline-error" role="alert">{error}</p>}
  </section>;
}
