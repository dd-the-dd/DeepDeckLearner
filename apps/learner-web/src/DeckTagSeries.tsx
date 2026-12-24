import { useState } from 'react';

import type { DeckSummary } from './api';
import TagChip from './DeckTag';
import { DRAFT_TAG, allTags, tagClass, tagSeries } from './deck-library';
import './deck-library.css';

/** "Add every deck tagged": a whole series of decks by tag (every meta deck and every contender,
 * say) enters a tournament at once. Draft decks never join a series: pick one by hand on an
 * entrant row. Each deck is listed with its pilot; untick one to leave it out. */
export default function DeckTagSeries({ decks, entered, pilotName, onAdd }: {
  /** The decks of the tournament's format. */
  decks: DeckSummary[];
  /** Deck ids already in the field: not added twice. */
  entered: Set<string>;
  /** Who would pilot the deck, or null when no agent masters it. */
  pilotName: (deckId: string) => string | null;
  onAdd: (decks: DeckSummary[]) => void;
}) {
  const [tags, setTags] = useState<string[]>([]);
  const [all, setAll] = useState(false);
  const [out, setOut] = useState<Set<string>>(new Set());
  const offered = allTags(decks).filter((tag) => tag !== DRAFT_TAG && decks.some((deck) => deck.tags?.includes(tag)));
  if (!offered.length) return null;
  const matches = tagSeries(decks, tags, all ? 'all' : 'any').filter((deck) => !entered.has(deck.id));
  const entering = matches.filter((deck) => !out.has(deck.id) && pilotName(deck.id));
  const drafts = decks.filter((deck) => deck.tags?.includes(DRAFT_TAG)).length;
  return <div className="deck-tag-series" role="group" aria-label="Add decks by tag">
    <span className="entrant-bulk-label">Add every deck tagged</span>
    <div className="dl-chips">
      {offered.map((tag) => { const on = tags.includes(tag); return <button key={tag} type="button" aria-pressed={on} className={on ? tagClass(tag) : 'deck-tag deck-tag-off'} onClick={() => setTags(on ? tags.filter((item) => item !== tag) : [...tags, tag])}>{on ? '✓' : '＋'} {tag} <small>{decks.filter((deck) => deck.tags?.includes(tag) && !deck.tags.includes(DRAFT_TAG)).length}</small></button>; })}
      {drafts > 0 && <span className="deck-tag deck-tag-draft" title="Draft decks stay out of a tag series: pick one by hand on an entrant row"><s>draft</s> {drafts}</span>}
    </div>
    {tags.length > 1 && <label className="dl-check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Only decks with all of these tags</label>}
    {tags.length > 0 && <>
      <div className="dl-head-row"><strong>{matches.length} deck{matches.length === 1 ? '' : 's'} match · {entering.length} will enter</strong><small>Untick a deck to leave it out.</small></div>
      <ul>{matches.map((deck) => {
        const pilot = pilotName(deck.id);
        const on = Boolean(pilot) && !out.has(deck.id);
        return <li key={deck.id}>
          <input type="checkbox" aria-label={`Include ${deck.name}`} checked={on} disabled={!pilot} onChange={() => setOut((current) => { const next = new Set(current); if (next.has(deck.id)) next.delete(deck.id); else next.add(deck.id); return next; })} />
          <span>{deck.name}</span>
          <small>{pilot ? `Pilot: ${pilot}` : 'No agent masters this deck'}</small>
          <span className="dl-chips">{(deck.tags ?? []).map((tag) => <TagChip key={tag} tag={tag} />)}</span>
        </li>;
      })}</ul>
      <div className="entrant-bulk-row"><button type="button" disabled={!entering.length} onClick={() => { onAdd(entering); setTags([]); setOut(new Set()); }}>Add {entering.length} deck{entering.length === 1 ? '' : 's'}</button></div>
    </>}
  </div>;
}
