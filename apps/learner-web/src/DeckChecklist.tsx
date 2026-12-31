import { memo, useCallback, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

import type { DeckSummary } from './api';
import TagChip from './DeckTag';
import { DeckArtwork, ManaColors } from './DeckVisuals';
import EmptyState from './EmptyState';
import './deck-library.css';

/** Whether a deck can enter: `reason` says in plain words why it cannot, `note` warns without
 * blocking (it plays an adjusted copy, for example), `pilot` is who would play it. */
export type DeckEntry = { reason?: string; note?: string; pilot?: string };

type TileProps = DeckEntry & { deck: DeckSummary; times: number; onToggle: (deck: DeckSummary, on: boolean) => void };

/** One deck. Memoized, so ticking one of a hundred decks draws one tile again. */
const DeckTile = memo(function DeckTile({ deck, times, reason, note, pilot, onToggle }: TileProps) {
  const on = times > 0;
  // A deck already entered can always be taken out, even when it could not enter now.
  const disabled = !on && Boolean(reason);
  const lines = [reason, note, times > 1 ? `Entered ${times} times: unticking removes ${times === 2 ? 'both' : `all ${times}`}.` : undefined].filter(Boolean);
  const describedBy = lines.length ? `deck-check-${deck.id}` : undefined;
  return <li className={disabled ? 'is-disabled' : on ? 'is-on' : undefined}>
    <label>
      <input type="checkbox" aria-label={deck.name} aria-describedby={describedBy} checked={on} disabled={disabled} onChange={(event) => onToggle(deck, event.target.checked)} />
      <DeckArtwork deck={deck} />
      <span className="deck-check-text">
        <strong>{deck.name}</strong>
        <span className="deck-check-facts">{deck.colors && <ManaColors colors={deck.colors} />}{(deck.tags ?? []).map((tag) => <TagChip key={tag} tag={tag} />)}</span>
        {pilot && !reason && <small>{pilot}</small>}
        {lines.length > 0 && <span id={describedBy} className={reason ? 'deck-check-reason' : 'deck-check-note'}>{lines.join(' ')}</span>}
      </span>
    </label>
  </li>;
});

const searchable = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** The decks of a competition as a grid of checkboxes. It keeps no selection of its own: a deck is
 * ticked when the entrants list holds it. "Select all" and "Clear all" act on the decks shown. */
export default function DeckChecklist({ decks, entered, entryOf, summary, onToggle, onSelectAll, onClearAll }: {
  decks: DeckSummary[];
  /** How many AI entrants play each deck. */
  entered: ReadonlyMap<string, number>;
  entryOf: (deck: DeckSummary) => DeckEntry;
  /** What follows the number of decks chosen: the planned matches. */
  summary: ReactNode;
  onToggle: (deck: DeckSummary, on: boolean) => void;
  onSelectAll: (shown: DeckSummary[]) => void;
  onClearAll: (shown: DeckSummary[]) => void;
}) {
  const [query, setQuery] = useState('');
  const latest = useRef(onToggle);
  useLayoutEffect(() => { latest.current = onToggle; });
  const toggle = useCallback((deck: DeckSummary, on: boolean) => latest.current(deck, on), []);
  const words = searchable(query).split(/\s+/).filter(Boolean);
  const shown = decks.filter((deck) => words.every((word) => searchable(deck.name).includes(word)));
  const ticked = shown.filter((deck) => entered.has(deck.id)).length;
  const elsewhere = entered.size - ticked;
  return <section className="deck-checklist" aria-label="Choose decks">
    <div className="deck-checklist-bar">
      <input type="search" aria-label="Search decks by name" placeholder="Search a deck by name" value={query} onChange={(event) => setQuery(event.target.value)} />
      <button type="button" disabled={!shown.length} onClick={() => onSelectAll(shown)}>Select all</button>
      <button type="button" disabled={!ticked} onClick={() => onClearAll(shown)}>Clear all</button>
    </div>
    <p className="deck-checklist-count" aria-live="polite"><strong>{entered.size} deck{entered.size === 1 ? '' : 's'} chosen</strong> · {summary}{elsewhere > 0 && <small>{elsewhere} chosen deck{elsewhere === 1 ? ' is' : 's are'} not shown here; Clear all keeps {elsewhere === 1 ? 'it' : 'them'}.</small>}</p>
    {shown.length ? <ul>{shown.map((deck) => <DeckTile key={deck.id} deck={deck} times={entered.get(deck.id) ?? 0} {...entryOf(deck)} onToggle={toggle} />)}</ul>
      : <EmptyState title={query.trim() ? 'No deck matches' : 'No deck here yet'}>{query.trim() ? 'Try another name, or clear the search.' : 'Add a deck of this format in Decks, then tick it here.'}</EmptyState>}
  </section>;
}
