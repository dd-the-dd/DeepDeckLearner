import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import EntityLabels, { parseLabels, supportsEntityLabels } from './EntityLabels';

import AsyncActionButton from './AsyncActionButton';
import DeckLegalityNotice from './DeckLegalityNotice';
import CardResearch from './CardResearch';
import DeckStudies, {type StudyDraft} from './DeckStudies';
import { DeckPlaybookPanel } from './DeckPlaybookStatus';
import DeckKeyCards from './DeckKeyCards';
import DeckLibrary from './DeckLibrary';
import { saveLeagueLibrary, savedLeagueLibrary } from './saved-league-library';
import DeckReader from './DeckReader';
import DeckCards, { DeckCardPreview, DeckCurve } from './DeckCards';
import DeckConflict from './DeckConflict';
import { copies, deckListText, DECK_SECTIONS, isGamePiece } from './deck-page';
import './deck-page.css';
import DeckSyncAll from './DeckSyncAll';
import {mergeStudyNotes} from './deck-studies';
import { DeckArtwork, ManaColors } from './DeckVisuals';
import Notice from './Notice';
import { formatLabel } from './deck-search';
import EmptyState from './EmptyState';
import FormatPicker from './FormatPicker';
import {
  autocompleteCards,
  ApiError,
  createDeckWorkspace,
  downloadDeck,
  forkDeckWorkspace,
  loadDeckWorkspace,
  loadDeckWorkspaces,
  loadServerDeckWorkspaces,
  importServerDeckWorkspace,
  loadDeckLibrary,
  saveDeckWorkspace,
  syncDeckWorkspace,
  searchDeckPage,
  type DeckSiteCopy,
  type DeckSummary,
  type DeckWorkspace,
  type DeckWorkspaceCard,
  type DeckWorkspaceSummary,
  type AccountStatus,
  type ServerDeckWorkspace,
  type DeckLibrary as LeagueLibrary,
} from './api';

type Format = 'legacy' | 'commander';
type Section = DeckWorkspaceCard['section'];

const cardTags = (text: string) => [...new Set(text.split(',').map(t=>t.trim()).filter(Boolean))];

function colors(deck: DeckSummary) {
  return <ManaColors colors={deck.colors} />;
}

function DeckEditor({
  initial,
  onBack,
  onChanged,
  openAssistant,
  account,
  openSettings,
  onDirtyChange,
  onCreateAgent,
}: {
  initial: DeckWorkspace;
  onBack: () => void;
  onChanged: () => void | Promise<void>;
  openAssistant: () => void;
  /** The account deck sync goes through (see DeckWorkshop). */
  account: AccountStatus | null;
  openSettings: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  onCreateAgent?: (deck:DeckWorkspace) => void;
}) {
  const [deck, setDeck] = useState(initial);
  const [entityTags, setEntityTags] = useState((initial.tags ?? []).join(', '));
  const [entityCollections, setEntityCollections] = useState((initial.collections ?? []).join(', '));
  const savedText = useRef(initial);
  const [studies,setStudies] = useState<StudyDraft>(()=>({combos:structuredClone(initial.combos ?? []),openingHands:structuredClone(initial.openingHands ?? [])}));
  const [studyEditorOpen,setStudyEditorOpen] = useState(false);
  const [studyEpoch,setStudyEpoch] = useState(0);
  const studyDirty = JSON.stringify(studies.combos)!==JSON.stringify(savedText.current.combos ?? []) || JSON.stringify(studies.openingHands)!==JSON.stringify(savedText.current.openingHands ?? []);
  const studyPayload = {combos:studies.combos,openingHands:studies.openingHands};
  const [tagDraft,setTagDraft] = useState<{name:string;section:Section;text:string;version:number}|null>(null);
  const [localConflict, setLocalConflict] = useState<DeckWorkspace | null>(null);
  const labelsDirty = JSON.stringify(parseLabels(entityTags)) !== JSON.stringify(savedText.current.tags ?? []) || JSON.stringify(parseLabels(entityCollections)) !== JSON.stringify(savedText.current.collections ?? []);
  const detailsDirty = labelsDirty || deck.name !== savedText.current.name || deck.description !== savedText.current.description;
  const unsaved = detailsDirty || tagDraft !== null || studyDirty || studyEditorOpen;
  const labelPayload = supportsEntityLabels(initial) ? {tags: parseLabels(entityTags), collections: parseLabels(entityCollections)} : {};
  function accept(updated: DeckWorkspace,keepStudyDraft=false) {
    savedText.current = updated; setDeck(updated);
    setEntityTags((updated.tags ?? []).join(', '));setEntityCollections((updated.collections ?? []).join(', '));
    setLocalConflict(null);
    setTagDraft(null);
    if(!keepStudyDraft) {setStudies({combos:structuredClone(updated.combos ?? []),openingHands:structuredClone(updated.openingHands ?? [])});setStudyEditorOpen(false);setStudyEpoch(value=>value+1);}
  }
  useEffect(() => {
    if(initial === savedText.current) return;
    if(initial.id===deck.id && initial.version<savedText.current.version) return;
    if (initial.id === deck.id && initial.version !== savedText.current.version && unsaved) {
      setLocalConflict(initial); return;
    }
    if (!unsaved || initial.id !== deck.id) accept(initial);
    else setDeck(current => ({...initial,name:current.name,description:current.description}));
  }, [initial]);
  const [section, setSection] = useState<Section>('main');
  const [query, setQuery] = useState('');
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {onDirtyChange?.(unsaved || saving);return () => onDirtyChange?.(false);}, [unsaved,saving,onDirtyChange]);
  useEffect(() => {
    if (!unsaved && !saving) return;
    const warn=(event: BeforeUnloadEvent)=>{event.preventDefault();event.returnValue='';};
    window.addEventListener('beforeunload',warn);return ()=>window.removeEventListener('beforeunload',warn);
  }, [unsaved,saving]);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState<'sync' | 'publish' | 'pull' | null>(null);
  const [preview, setPreview] = useState('');
  const total = useMemo(() => deck.cards.filter((card) => card.section !== 'considering' && !card.isGamePiece && !card.isToken).reduce((sum, card) => sum + card.quantity, 0), [deck.cards]);

  useEffect(() => {
    window.localStorage.setItem('deepdeck.activeDeckId', initial.id);
  }, [initial.id]);

  useEffect(() => {
    const value = query.trim();
    if (value.length < 2) { setSuggestions([]); return; }
    const timer = window.setTimeout(() => {
      void autocompleteCards(value).then(setSuggestions).catch(() => setSuggestions([]));
    }, 180);
    return () => window.clearTimeout(timer);
  }, [query]);

  async function persist(payload: Parameters<typeof saveDeckWorkspace>[1], success: string,saveStudies=false) {
    if(studyEditorOpen) {setError('Apply or cancel the open study note before saving other deck edits.');return false;}
    if (localConflict) {setError('Resolve the local version conflict before saving. Your draft is preserved.');return false;}
    setSaving(true);
    setError('');
    setMessage('');
    try {
      const updated = await saveDeckWorkspace(deck.id, { name: deck.name, description: deck.description, ...labelPayload, ...(saveStudies && studyDirty?studyPayload:{}), ...payload, expectedVersion: payload.expectedVersion ?? deck.version });
      accept(updated,!saveStudies && studyDirty);
      setMessage(success);
      await onChanged();
      return true;
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        try {setLocalConflict(await loadDeckWorkspace(deck.id));} catch { /* Keep the draft even if reload is unavailable. */ }
      }
      setError(reason instanceof Error ? reason.message : 'The deck could not be saved.');
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function leaveEditor() {
    if(studyEditorOpen) {setError('Apply or cancel the open study note before returning to the library.');return;}
    if (tagDraft) {setError('Finish saving the card tags before leaving, or resolve the local conflict.');return;}
    if (detailsDirty || studyDirty) {
      if (!await persist({}, 'Deck details saved.',true)) return;
    }
    onBack();
  }

  async function saveDetails() {
    if (tagDraft) {
      const cards=deck.cards.map(c=>c.name===tagDraft.name && c.section===tagDraft.section?{...c,tags:cardTags(tagDraft.text)}:c);
      return persist({cards,expectedVersion:tagDraft.version},'Deck details and card tags saved.',true);
    }
    return persist({},'Deck details saved.',true);
  }

  async function keepDraftDetails() {
    if(studyEditorOpen) {setError('Apply or cancel the open study note before combining deck versions.');return;}
    if (!localConflict) return;
    setSaving(true);setError('');
    try {
      const payload: Parameters<typeof saveDeckWorkspace>[1] = {expectedVersion:localConflict.version};
      if (deck.name !== savedText.current.name) payload.name=deck.name;
      if (deck.description !== savedText.current.description) payload.description=deck.description;
      if (JSON.stringify(parseLabels(entityTags))!==JSON.stringify(savedText.current.tags ?? [])) payload.tags=parseLabels(entityTags);
      if (JSON.stringify(parseLabels(entityCollections))!==JSON.stringify(savedText.current.collections ?? [])) payload.collections=parseLabels(entityCollections);
      if(JSON.stringify(studies.combos)!==JSON.stringify(savedText.current.combos ?? [])) payload.combos=mergeStudyNotes(savedText.current.combos ?? [],studies.combos,localConflict.combos ?? []);
      if(JSON.stringify(studies.openingHands)!==JSON.stringify(savedText.current.openingHands ?? [])) payload.openingHands=mergeStudyNotes(savedText.current.openingHands ?? [],studies.openingHands,localConflict.openingHands ?? []);
      if (tagDraft) {
        const matches=localConflict.cards.filter(c=>c.name===tagDraft.name && c.section===tagDraft.section);
        if (matches.length!==1) throw new Error('The edited card moved or was removed. Your tag text is preserved; load the latest deck and reapply it to the intended card.');
        payload.cards=localConflict.cards.map(c=>c===matches[0]?{...c,tags:cardTags(tagDraft.text)}:c);
      }
      const updated=await saveDeckWorkspace(deck.id,payload);accept(updated);
      setMessage('Only your edited details were applied to the latest deck. Other changes were kept.');await onChanged();
    } catch(reason) {
      if(reason instanceof ApiError && reason.status===409) {try {setLocalConflict(await loadDeckWorkspace(deck.id));} catch { /* Preserve the draft. */ }}
      setError(reason instanceof Error?reason.message:'Your draft could not be reapplied.');
    } finally {setSaving(false);}
  }

  async function synchronize(action: 'sync' | 'publish' | 'pull', replace = false, combined: Partial<DeckSiteCopy> = {}) {
    if(studyEditorOpen) {setError('Apply or cancel the open study note before synchronizing.');return;}
    if (tagDraft) {setError('Finish saving the card tags before synchronizing.');return;}
    if (localConflict) {setError('Resolve the local version conflict before synchronizing.');return;}
    setSaving(true); setError(''); setMessage(''); setConflict(null);
    let savingDetails = false;
    let expectedVersion = deck.version;
    try {
      // Save text fields first as card edits already persist automatically.
      // A pull must not overwrite unsent form edits without conflict protection.
      if (detailsDirty || studyDirty || Object.keys(combined).length) {
        savingDetails = true;
        const saved = await saveDeckWorkspace(deck.id, { name: deck.name, description: deck.description, ...labelPayload, ...(studyDirty?studyPayload:{}), ...combined, expectedVersion: deck.version });
        accept(saved);
        expectedVersion = saved.version;
        savingDetails = false;
      }
      const updated = await syncDeckWorkspace(deck.id, action, replace, expectedVersion);
      accept(updated);
      setMessage(action === 'publish' ? 'Published on the League. Your local agent keeps this deck attached.' : action === 'pull' ? 'Site changes downloaded. Your previous local revision is backed up.' : 'Draft saved to your League account.');
      await onChanged();
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        if (savingDetails || reason.code === 'local_deck_revision_conflict') {try {setLocalConflict(await loadDeckWorkspace(deck.id));} catch { /* Draft stays local. */ }}
        else setConflict(action);
      }
      setError(reason instanceof Error ? reason.message : 'Synchronization failed. Your local deck is still saved.');
    } finally { setSaving(false); }
  }

  async function addCard(name: string, reportFailure = false) {
    const cardName = name.trim();
    if (!cardName) return;
    const existing = deck.cards.findIndex((card) => card.name.toLocaleLowerCase() === cardName.toLocaleLowerCase() && card.section === section);
    const cards = deck.cards.map((card) => ({ ...card, tags: [...card.tags] }));
    if (existing >= 0) cards[existing].quantity += 1;
    else cards.push({ name: cardName, quantity: 1, section, tags: [] });
    setQuery('');
    setSuggestions([]);
    if (!await persist({ cards }, `${cardName} added.`) && reportFailure) throw new Error(`${cardName} could not be saved. Please try again.`);
  }

  async function changeCard(index: number, patch: Partial<DeckWorkspaceCard>, expectedVersion = deck.version) {
    // Moved to a zone that already holds the card: the copies join the ones there.
    const moved = deck.cards[index];
    const joined = patch.section && patch.section !== moved.section
      ? deck.cards.findIndex((card, cardIndex) => cardIndex !== index && card.section === patch.section && card.name.toLocaleLowerCase() === moved.name.toLocaleLowerCase()) : -1;
    const cards = joined >= 0
      ? deck.cards.map((card, cardIndex) => cardIndex === joined ? { ...card, quantity: card.quantity + moved.quantity, tags: [...new Set([...card.tags, ...moved.tags])] } : card).filter((_, cardIndex) => cardIndex !== index)
      : deck.cards.map((card, cardIndex) => cardIndex === index ? { ...card, ...patch } : card);
    await persist({ cards, expectedVersion }, 'Card updated.');
  }

  async function removeCard(index: number) {
    const name = deck.cards[index].name;
    await persist({ cards: deck.cards.filter((_, cardIndex) => cardIndex !== index) }, `${name} removed.`);
  }

  const main = deck.cards.filter((card) => !['considering', 'sideboard'].includes(card.section) && !isGamePiece(card));
  const side = deck.cards.filter((card) => card.section === 'sideboard' && !isGamePiece(card));
  const shown = deck.cards.find((card) => card.name === preview) ?? deck.cards[0];
  const sync = deck.syncStatus;
  async function copyList() {
    try { await navigator.clipboard.writeText(deckListText(deck.cards)); setError(''); setMessage('Deck list copied.'); }
    catch { setError('The deck list could not be copied. Allow clipboard access and try again.'); }
  }

  return <div className="deck-page">
    <nav className="deck-page-breadcrumb" aria-label="Breadcrumb"><button className="text-action" type="button" disabled={saving} onClick={() => void leaveEditor()}>← Library</button><span>{formatLabel(deck.format)} / {deck.name} · {total} playable cards · revision {deck.version}</span></nav>
    <section className="deck-page-header" aria-label="Deck settings">
      <fieldset className="deck-page-identity" disabled={saving}>
        <input aria-label="Deck name" className="deck-page-title" value={deck.name} placeholder="Untitled deck" onChange={(event) => setDeck({ ...deck, name: event.target.value })} />
        <FormatPicker ariaLabel="Deck format" value={deck.format} onChange={(format) => { if (format !== deck.format) void persist({ format }, `Format changed to ${formatLabel(format)}.`); }} />
        <textarea aria-label="Game plan" rows={2} value={deck.description} onChange={(event) => setDeck({ ...deck, description: event.target.value })} placeholder="What should this deck accomplish? The assistant uses this plan when teaching an agent." />
      </fieldset>
      <div className="deck-page-save"><span>{saving ? 'Saving…' : unsaved ? 'Unsaved changes' : 'Saved on this computer'}</span><AsyncActionButton className="primary-action" loading={saving} disabled={Boolean(localConflict) || studyEditorOpen} loadingLabel="Saving…" onClick={() => void saveDetails()}>Save deck</AsyncActionButton></div>
      <dl className="deck-page-summary"><div><dt>Main</dt><dd>{copies(main)}</dd></div><div><dt>Sideboard</dt><dd>{copies(side)}</dd></div><div><dt>League</dt><dd>{sync?.needsPublishing === false ? 'Published' : sync?.linked ? 'Draft' : 'Not sent'}</dd></div></dl>
      <div className="deck-page-tools" aria-label="Deck tools">
        <button type="button" onClick={openAssistant}>✦ Ask the deck assistant</button>
        <button type="button" disabled={!total} onClick={() => void copyList()}>Copy list</button>
        {onCreateAgent && <button type="button" title="Prepare a private Python agent with this saved deck attached. Nothing is published or launched yet." disabled={saving || unsaved || Boolean(localConflict) || !total} onClick={() => onCreateAgent(savedText.current)}>Create an agent for this deck →</button>}
      </div>
      {onCreateAgent && (unsaved || !total) && <small className="deck-page-hint">{total ? 'Save your deck and finish open notes or card tags before creating its agent.' : 'Add playable cards before preparing an agent.'}</small>}
    </section>

    <section className="deck-sync-bar" aria-label="Deck synchronization">
      <div><span className={`sync-indicator ${sync?.linked ? 'linked' : ''}`} /><div><strong>{sync?.needsPublishing === false ? 'Published on the League' : sync?.linked ? sync.needsUpload ? 'Local changes to sync' : 'Site draft saved · not published' : 'Private local draft'}</strong><small>{sync?.syncedAt ? `Last synced ${new Date(sync.syncedAt).toLocaleString()}` : 'Keep your list here, or connect it to your League account.'}</small></div></div>
      {account?.valid ? <div className="sync-buttons"><AsyncActionButton loading={saving} loadingLabel="Syncing…" onClick={() => void synchronize('sync')}>Save to site</AsyncActionButton><AsyncActionButton className="primary-action" loading={saving} loadingLabel="Publishing…" onClick={() => void synchronize('publish')}>Publish for League</AsyncActionButton>{sync?.linked && <button type="button" disabled={saving} onClick={() => void synchronize('pull')}>Download site changes</button>}</div> : <button className="secondary-action" type="button" onClick={openSettings}>Connect to sync</button>}
    </section>
    {conflict && <DeckConflict deck={deck} reason={error} busy={saving} onUseSite={() => void synchronize('pull', true)} onUseLocal={() => void synchronize(conflict === 'publish' ? 'publish' : 'sync', true)} onCombine={(changes) => void synchronize(conflict === 'publish' ? 'publish' : 'sync', true, changes)} onCancel={() => { setConflict(null); setError(''); }} />}
    {localConflict && <section className="sync-conflict local-deck-conflict" role="alert"><strong>This local deck has a newer version</strong><p>Your draft is preserved. The copilot or another window saved revision {localConflict.version}. Load it, or explicitly reapply only your edited details and card tags. Unsaved card actions must be repeated after loading the latest deck.</p><div><button type="button" disabled={saving} onClick={()=>{accept(localConflict);setError('');setMessage('Latest local deck loaded. The unsaved draft was discarded.');}}>Load latest deck</button><button type="button" disabled={saving || !unsaved} onClick={()=>void keepDraftDetails()}>Keep my edited details</button></div>{tagDraft && <p>Unsaved tags for {tagDraft.name}: <code>{tagDraft.text}</code></p>}</section>}
    <DeckLegalityNotice legality={deck.legality} />
    <fieldset className="deck-page-labels" disabled={saving}>{supportsEntityLabels(initial) ? <EntityLabels tags={entityTags} collections={entityCollections} onChange={(field, value) => field === 'tags' ? setEntityTags(value) : setEntityCollections(value)} /> : <p>Restart the app after your active games finish to enable tags and collections.</p>}</fieldset>

    <section className="deck-page-add feature-card" aria-label="Add cards">
      <form className="deck-card-search" onSubmit={(event) => { event.preventDefault(); void addCard(query); }}><span>＋</span><input aria-label="Card to add" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Add a card…" disabled={saving} /><select aria-label="Add to zone" value={section} onChange={(event) => setSection(event.target.value as Section)}>{DECK_SECTIONS.filter((item) => deck.format === 'commander' || item.id !== 'commander').map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</select><button type="submit" disabled={!query.trim() || saving}>Add</button>{suggestions.length > 0 && <div className="card-suggestions">{suggestions.slice(0, 8).map((name) => <button type="button" onClick={() => void addCard(name)} key={name}>{name}</button>)}</div>}</form>
      <CardResearch key={deck.id} deckId={deck.id} format={deck.format} zone={DECK_SECTIONS.find((item) => item.id === section)?.label || section} disabled={saving} onAdd={(name) => addCard(name, true)} />
    </section>
    <div className="deck-page-layout">
      <div className="deck-page-side">
        <DeckCardPreview card={shown} />
        <DeckCurve cards={deck.cards} />
        <DeckKeyCards cards={deck.cards} value={deck.keyCards ?? []} disabled={saving} onChange={(keyCards) => void persist({ keyCards }, 'Key cards saved.')} />
        <DeckPlaybookPanel deckId={deck.id} format={deck.format} />
      </div>
      {deck.cards.length ? <DeckCards cards={deck.cards} commander={deck.format === 'commander'} disabled={saving} onPreview={(card) => setPreview(card.name)}
        onQuantity={(index, quantity) => void changeCard(index, { quantity })} onSection={(index, target) => void changeCard(index, { section: target })} onRemove={(index) => void removeCard(index)}
        tagField={(card, index) => <input aria-label={`Tags for ${card.name}`} disabled={saving || Boolean(tagDraft && (tagDraft.name!==card.name || tagDraft.section!==card.section))} value={tagDraft?.name===card.name && tagDraft.section===card.section?tagDraft.text:card.tags.join(', ')} placeholder="Add tags" onChange={event=>setTagDraft({name:card.name,section:card.section,text:event.target.value,version:tagDraft?.version ?? deck.version})} onBlur={(event) => { const tags = cardTags(event.target.value); if (tags.join('|') !== card.tags.join('|')) void changeCard(index, { tags }, tagDraft?.version ?? deck.version); else setTagDraft(null); }} />} />
        : <EmptyState icon="◇" title="This deck is empty">Search for an exact card name above or ask the assistant to shape the list.</EmptyState>}
    </div>
    <DeckStudies key={`${deck.id}:study:${studyEpoch}`} value={studies} cards={deck.cards} serverState={deck.serverState} version={deck.version} disabled={saving} dirty={studyDirty} onSave={saveDetails} saveDisabled={Boolean(localConflict)} onChange={setStudies} onEditingChange={setStudyEditorOpen} onDiscard={()=>setStudies({combos:structuredClone(savedText.current.combos ?? []),openingHands:structuredClone(savedText.current.openingHands ?? [])})} openAssistant={openAssistant} latest={localConflict?{combos:localConflict.combos ?? [],openingHands:localConflict.openingHands ?? []}:undefined}/>
    {studyEditorOpen && <Notice>Apply or cancel the study note before saving the deck. Your form is not saved yet.</Notice>}
    {/* In view wherever the page is scrolled: a refused change must never look like a dead button. */}
    {(message || error) && <div className={`deck-page-notice${error ? ' failed' : ''}`} key={error || message}><Notice tone={error ? 'error' : 'success'} role="status">{error || message}</Notice></div>}
  </div>;
}

export default function DeckWorkshop({
  downloaded,
  onImported,
  openAssistant,
  revisionKey = 0,
  account,
  openSettings,
  onDirtyChange,
  onCreateAgent,
  deckId,
  onDeckChange,
}: {
  downloaded: DeckSummary[];
  onImported: () => void | Promise<void>;
  openAssistant: () => void;
  revisionKey?: number;
  /** The account deck sync goes through: the owner of the League API key.
   * Sync controls show when it is valid. */
  account: AccountStatus | null;
  openSettings: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  onCreateAgent?: (deck:DeckWorkspace) => void;
  /** Deck named by the URL (/decks/:id) and the callback when the open deck changes. */
  deckId?: string;
  onDeckChange?: (id: string | null) => void;
}) {
  const [workspaces, setWorkspaces] = useState<DeckWorkspaceSummary[]>([]);
  const [editor, setEditor] = useState<DeckWorkspace | null>(null);
  const editorDirty = useRef(false);
  const trackDirty = useCallback((dirty: boolean) => {editorDirty.current=dirty;onDirtyChange?.(dirty);},[onDirtyChange]);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<DeckSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [serverDecks, setServerDecks] = useState<ServerDeckWorkspace[]>([]);
  const [serverLoading, setServerLoading] = useState(false);
  const [serverError, setServerError] = useState('');
  /** Another player's deck, opened to read. */
  const [reading, setReading] = useState<DeckSummary | null>(null);
  // The last listing shows at once; the League is read again behind it.
  const [league, setLeagueState] = useState<LeagueLibrary | null>(savedLeagueLibrary);
  const setLeague = (value: LeagueLibrary | null) => { saveLeagueLibrary(value); setLeagueState(value); };
  const [leagueError, setLeagueError] = useState('');

  /** The newest read wins: an older one never brings back what was just changed. */
  const leagueRead = useRef(0);

  async function refreshLeague() {
    if (!account) return;
    // Only a refused key empties the list. `valid: null` is a League that did not answer in time.
    if (account.valid === false) { ++leagueRead.current; setLeague(null); setLeagueError(''); return; }
    const read = ++leagueRead.current;
    try { const value = await loadDeckLibrary(); if (read === leagueRead.current) { setLeague(value); setLeagueError(''); } }
    catch (reason) { if (read === leagueRead.current) setLeagueError(reason instanceof Error ? `Your League decks could not be loaded: ${reason.message}` : 'Your League decks could not be loaded.'); }
  }

  async function refreshServer() {
    setServerLoading(true); setServerError('');
    try { setServerDecks(await loadServerDeckWorkspaces()); }
    catch (reason) { setServerError(reason instanceof Error ? reason.message : 'Your site decks could not be loaded.'); }
    finally { setServerLoading(false); }
  }

  useEffect(() => { if (account?.valid) void refreshServer(); else if (account?.valid === false) setServerDecks([]); if (account?.valid !== null || !league) void refreshLeague(); }, [account?.valid]);

  async function openServerDeck(workspace: ServerDeckWorkspace) {
    setBusy(workspace.id); setServerError('');
    try {
      const existing = workspaces.find((item) => item.syncStatus?.workspaceId === workspace.id);
      const opened = existing ? await loadDeckWorkspace(existing.id) : await importServerDeckWorkspace(workspace.id);
      setEditor(opened); await refresh();
    } catch (reason) { setServerError(reason instanceof Error ? reason.message : 'Import failed.'); }
    finally { setBusy(''); }
  }

  async function refresh() {
    setWorkspaces(await loadDeckWorkspaces());
    await onImported();
  }

  useEffect(() => {
    let active = true;
    void loadDeckWorkspaces().then((items) => { if (active) setWorkspaces(items); }).catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'The local library could not be loaded.'); });
    const target = editorDirty.current ? editor?.id ?? window.localStorage.getItem('deepdeck.activeDeckId') : window.localStorage.getItem('deepdeck.activeDeckId');
    if (editorDirty.current && editor) window.localStorage.setItem('deepdeck.activeDeckId',editor.id);
    if (revisionKey > 0 && target) void loadDeckWorkspace(target).then((updated) => { if (active) setEditor(updated); }).catch(() => undefined);
    return () => { active = false; };
  }, [revisionKey]);

  const reportedDeck = useRef<string | null>(null);
  useEffect(() => {
    const id = editor?.id ?? null;
    if (id === reportedDeck.current) return;
    reportedDeck.current = id;
    onDeckChange?.(id);
  }, [editor?.id, onDeckChange]);
  // Back/forward or a bookmark: open the named deck, or return to the library.
  useEffect(() => {
    if ((deckId ?? null) === (editor?.id ?? null)) return;
    if (!deckId) { if (!editorDirty.current) setEditor(null); return; }
    if (editorDirty.current) return;
    let active = true;
    window.localStorage.setItem('deepdeck.activeDeckId', deckId);
    void loadDeckWorkspace(deckId).then((opened) => { if (active) setEditor(opened); })
      .catch(() => { if (active) { setError('This deck is no longer in your library.'); onDeckChange?.(null); } });
    return () => { active = false; };
    // Only a new URL id triggers a load; editor changes are reported above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deckId]);

  async function createNew(format: Format = 'legacy') {
    setBusy('new'); setError('');
    try { const created = await createDeckWorkspace({ name: `Untitled ${formatLabel(format)} deck`, format }); setEditor(created); await refresh(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The deck could not be created.'); }
    finally { setBusy(''); }
  }

  async function openDeck(deck: DeckSummary) {
    setBusy(deck.id); setError('');
    try { const opened = deck.id.startsWith('localdeck-') ? await loadDeckWorkspace(deck.id) : await forkDeckWorkspace(deck.id); setReading(null); setEditor(opened); await refresh(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The deck could not be opened.'); }
    finally { setBusy(''); }
  }

  async function search(event?: FormEvent) {
    event?.preventDefault(); setLoading(true); setError('');
    // Format is a folder, not a page mode: the League search covers both formats.
    try { setResults((await Promise.all((['legacy', 'commander'] as const).map((format) => searchDeckPage(query, format)))).flatMap((page) => page.items)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'League search failed.'); }
    finally { setLoading(false); }
  }

  async function importLeague(deck: DeckSummary) {
    setBusy(deck.id); setError('');
    try { await downloadDeck(deck.id); await refresh(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The deck could not be imported.'); }
    finally { setBusy(''); }
  }

  async function openLocal(deckId: string) {
    setBusy(deckId); setError('');
    try { setEditor(await loadDeckWorkspace(deckId)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The deck could not be opened.'); }
    finally { setBusy(''); }
  }

  if (editor) return <DeckEditor key={editor.id} initial={editor} onBack={() => setEditor(null)} onChanged={refresh} openAssistant={openAssistant} account={account} openSettings={openSettings} onDirtyChange={trackDirty} onCreateAgent={onCreateAgent} />;

  if (reading) return <DeckReader deck={reading} copying={busy === reading.id} error={error} onCopy={() => void openDeck(reading)} onBack={() => { setError(''); setReading(null); }} />;

  const library = downloaded.filter((deck) => deck.format === 'legacy' || deck.format === 'commander');
  return <div className="deck-workshop deck-workshop-v2">
    <section className="feature-card league-deck-search league-search-bar">
      <header className="feature-heading"><div><span className="section-kicker">Deep Deck League</span><h2>Find a starting point</h2><p>Search public lists, keep a local copy, or fork one into your workshop.</p></div><span className="sync-state"><i />{library.length} available locally</span></header>
      <form className="prominent-search" onSubmit={search}><span>⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search Delver, Reanimator, creator…" /><button type="submit" disabled={loading}>{loading ? 'Searching…' : 'Search League'}</button></form>
      <div className="filter-row"><button className="semantic-shortcut" type="button" onClick={openAssistant}>✦ Describe the deck you want</button></div>
      {results.length > 0 && <div className="search-results">{results.map((deck) => { const exists = downloaded.some((item) => item.id === deck.id); return <article key={deck.id}><DeckArtwork deck={deck} /><div><strong>{deck.name}</strong><small>{deck.creator || 'League player'} · {deck.playableCardCount} cards · v{deck.version}</small>{colors(deck)}</div><AsyncActionButton loading={busy === deck.id} loadingLabel="Importing…" disabled={exists || Boolean(busy)} onClick={() => void importLeague(deck)}>{exists ? 'On this computer' : 'Import'}</AsyncActionButton></article>; })}</div>}
      {!results.length && <div className="search-inspiration"><span>Not sure where to begin?</span><button type="button" onClick={openAssistant}>“Build a resilient Legacy tempo shell with a low curve”</button><button type="button" onClick={openAssistant}>“Find something similar to my Dimir list”</button></div>}
      {error && <Notice tone="error">{error}</Notice>}
    </section>
    <section className="feature-card deck-library-card">
      <header className="feature-heading"><div><span className="section-kicker">Your League decks</span><h2>Decks</h2><p>Your decks as the League files them: tags, folders, rating and key cards. Pull the decks you need to this computer, then teach an agent to pilot them.</p></div><div className="deck-library-actions">{account?.valid && <DeckSyncAll onSynced={async () => { await refresh(); await refreshServer(); await refreshLeague(); }} />}<AsyncActionButton className="primary-action" loading={busy === 'new'} loadingLabel="Creating…" onClick={() => void createNew()}>＋ New deck</AsyncActionButton></div></header>
      <DeckLibrary league={league} leagueError={leagueError} loading={!leagueError && !league && account?.valid !== false} connected={account?.valid === true || (account?.valid !== false && Boolean(league))} workspaces={workspaces} downloaded={library} onOpenLocal={openLocal} onOpenDownloaded={(deck) => { setError(''); setReading(deck); }} onCreate={() => void createNew()} onChanged={async () => { await refresh(); await refreshLeague(); }} />
    </section>
    <details className="feature-card owned-site-decks deck-workshop-strip"><summary><span className="section-kicker">Your League account</span><strong>My site decks</strong><small>{account?.valid ? `${serverDecks.length} on the site` : 'Not connected'}</small></summary><section>
      <header className="feature-heading"><div><span className="section-kicker">Your League account</span><h2>My site decks</h2><p>Continue a deck you started on the site, with its tags and sideboard.</p></div>{account?.valid ? <button type="button" disabled={serverLoading} onClick={() => void refreshServer()}>{serverLoading ? 'Refreshing…' : 'Refresh'}</button> : <button className="secondary-action" type="button" onClick={openSettings}>Connect my account</button>}</header>
      {account?.valid && !serverDecks.length && !serverLoading && !serverError && <Notice>No site drafts yet. Publish a local list above to start your collection.</Notice>}
      {serverLoading && <p role="status">Loading your site decks…</p>}
      <div className="owned-deck-list">{serverDecks.map((deck) => <article key={deck.id}><div><strong>{deck.name}</strong><small>{[deck.state?.format, deck.hasUnpublishedChanges ? 'Unpublished draft' : deck.version ? `Published v${deck.version}` : ''].filter(Boolean).join(' · ') || 'Site draft'}</small></div><AsyncActionButton loading={busy === deck.id} loadingLabel="Opening…" disabled={Boolean(busy)} onClick={() => void openServerDeck(deck)}>{workspaces.some((item) => item.syncStatus?.workspaceId === deck.id) ? 'Open local copy' : 'Import & edit'}</AsyncActionButton></article>)}</div>
      {serverError && <Notice tone="error">{serverError}</Notice>}
    </section></details>
  </div>;
}
