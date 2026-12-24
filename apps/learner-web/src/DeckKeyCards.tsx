import type { DeckWorkspaceCard } from './api';
import { keptKeyCards, toggleKeyCard } from './deck-library';
import './deck-library.css';

/** Stars the cards shown on this deck's tile in Decks, as on the site: the commander first,
 * then up to three starred cards; without a star the League shows the most expensive cards
 * that are not lands. Saved with the deck and sent to the League with it. */
export default function DeckKeyCards({ cards, value, disabled = false, onChange }: {
  cards: DeckWorkspaceCard[];
  value: string[];
  disabled?: boolean;
  onChange: (keyCards: string[]) => void;
}) {
  const starred = keptKeyCards(value, cards);
  const commanders = [...new Set(cards.filter((card) => card.section === 'commander').map((card) => card.name))];
  const slots = Math.max(0, 3 - commanders.length);
  const candidates = [...new Set(cards
    .filter((card) => ['main', 'companion'].includes(card.section) && !card.isToken && !card.isGamePiece && !commanders.includes(card.name))
    .map((card) => card.name))].sort((a, b) => a.localeCompare(b));
  return <details className="deck-key-cards">
    <summary><strong>Key cards</strong> <small>{starred.length ? `${starred.length} starred` : 'Automatic'}: shown on this deck&apos;s tile</small></summary>
    <p>{commanders.length > 0 && 'The commander comes first. '}Star up to {slots} {slots === 1 ? 'card' : 'cards'}.{' '}
      {starred.length > 0 && <button type="button" className="deck-key-reset" disabled={disabled} onClick={() => onChange([])}>Back to automatic</button>}</p>
    <ul>
      {commanders.map((name) => <li key={name}><span className="deck-key-star on" aria-hidden="true">★</span>{name}<small>commander</small></li>)}
      {candidates.map((name) => {
        const on = starred.includes(name);
        return <li key={name}><button type="button" className={`deck-key-star${on ? ' on' : ''}`} aria-pressed={on} aria-label={`Star ${name} as a key card`}
          disabled={disabled || (!on && starred.length >= slots)} onClick={() => onChange(toggleKeyCard(starred, name).slice(0, slots))}>{on ? '★' : '☆'}</button>{name}</li>;
      })}
    </ul>
  </details>;
}
