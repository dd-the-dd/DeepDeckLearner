import type { DeckLegality } from './api';
import './deck-legality.css';

const REASONS: Record<string, string> = {
  banned: 'banned',
  not_legal: 'not legal in this format',
  copy_limit: 'over the copy limit',
  sideboard_limit: 'sideboard over 15 cards',
  commander_to_main: 'commander marker moved to the main deck',
  color_identity: "outside the commander's colors",
  deck_size: 'over 100 cards',
};

/** Yellow when matches will leave cards out, red when the deck cannot be played. */
export default function DeckLegalityNotice({ legality, name }: { legality?: DeckLegality; name?: string }) {
  if (!legality || legality.status === 'ok') return null;
  const illegal = legality.status === 'illegal';
  return <div className={`deck-legality ${legality.status}`} role={illegal ? 'alert' : 'status'}>
    <strong>{name ? `${name}: ` : ''}{illegal ? 'This deck cannot be made legal' : 'Matches will play an adjusted copy of this deck'}</strong>
    <ul>
      {legality.problems.map(problem => <li key={problem}>{problem}</li>)}
      {legality.changes.map(change => <li key={`${change.name}:${change.section}:${change.reason}`}>{change.quantity}× {change.name} left out of the {change.section} — {REASONS[change.reason] ?? change.reason}</li>)}
    </ul>
    {!illegal && <small>Your saved list is not changed.</small>}
  </div>;
}
