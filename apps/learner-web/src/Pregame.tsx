import { useEffect, useMemo, useState } from 'react';

import type { DeckPresentation, Job } from './api';
import './pregame.css';

type Details = Job['details'];
type QuizCard = { name: string; imageUrl: string };

const BASICS = new Set(['Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Wastes']);
const CHOICES = 3;

/** How many agents are ready for the coming game, or null when none is preparing. All of a game's
 * agents are announced at once, although the Engine prepares them one after the other. */
// eslint-disable-next-line react-refresh/only-export-components -- shared with the tables that show it.
export function preparing(details: Details | undefined): { ready: number; total: number; startedAt: number } | null {
  const now = details?.preparation;
  if (!now || now.pending < 1) return null;
  const seats = details?.playerIds?.length ?? 0;
  const total = Math.max(now.ready + now.pending, seats - (details?.humanPlayerIds?.length ?? 0));
  return { ready: now.ready, total, startedAt: now.startedAtUnixMs };
}

/** The agents prepare one after the other: which one is at work. */
// eslint-disable-next-line react-refresh/only-export-components -- shared with the launch page.
export function preparingLabel({ ready, total }: { ready: number; total: number }): string {
  return total === 1 ? 'Preparing your opponent' : `Preparing player ${Math.min(ready + 1, total)} of ${total}`;
}

/** The cards worth guessing: one of each name, no basic land, no token. */
// eslint-disable-next-line react-refresh/only-export-components -- tested on its own.
export function quizCards(decks: DeckPresentation[]): QuizCard[] {
  const found = new Map<string, QuizCard>();
  for (const card of decks.flatMap(deck => deck.cards)) {
    const name = String(card.name ?? '').split(' // ')[0];
    const imageUrl = typeof card.imageUrl === 'string' ? card.imageUrl : '';
    if (!name || !imageUrl || BASICS.has(name) || card.isToken || card.isGamePiece) continue;
    if (!found.has(name)) found.set(name, { name, imageUrl });
  }
  return [...found.values()];
}

function shuffled<T>(items: T[]): T[] {
  const copy = [...items];
  for (let i = copy.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

function Quiz({ cards }: { cards: QuizCard[] }) {
  const [order] = useState(() => shuffled(cards));
  const [round, setRound] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const [score, setScore] = useState(0);
  const card = order[round % order.length];
  const names = useMemo(() => shuffled([card, ...shuffled(order.filter(other => other !== card)).slice(0, CHOICES - 1)]).map(item => item.name), [card, order]);
  const upcoming = order[(round + 1) % order.length];
  const right = picked === card.name;
  const answer = (name: string) => {
    if (picked) return;
    setPicked(name);
    if (name === card.name) setScore(value => value + 1);
  };
  return <section className="pregame-quiz" aria-labelledby="pregame-quiz-title">
    <header><h3 id="pregame-quiz-title">Guess the card</h3><span>{score} right{round + (picked ? 1 : 0) ? ` out of ${round + (picked ? 1 : 0)}` : ''}</span></header>
    <div className={`pregame-art${picked ? ' revealed' : ''}`}>{picked
      ? <img src={card.imageUrl} alt={card.name} />
      : <div className="pregame-art-window"><img key={card.name} src={card.imageUrl} alt="Artwork of the card to guess" /></div>}</div>
    <div className="pregame-choices" role="group" aria-label="Which card is it?">
      {names.map(name => <button key={name} type="button" aria-disabled={Boolean(picked)} className={picked ? name === card.name ? 'right' : name === picked ? 'wrong' : '' : ''} onClick={() => answer(name)}>{name}</button>)}
    </div>
    <footer>
      <p role="status">{picked ? right ? 'Right!' : `It was ${card.name}.` : 'Every card here is in play today.'}</p>
      <button type="button" disabled={!picked} onClick={() => { setPicked(null); setRound(value => value + 1); }}>Next card</button>
    </footer>
    <img className="pregame-preload" src={upcoming.imageUrl} alt="" aria-hidden="true" />
  </section>;
}

export type PregamePlayer = { name: string; deck?: string; flag?: { name: string; url: string } };

/** Shown while the agents study their decks: what is happening, who plays, and a game to pass the time.
 * `cards` must hold only cards this viewer may know: a player at the table gets their own deck. */
export default function Pregame({ players, cards, preparation, vote = false }: {
  players: PregamePlayer[];
  cards: QuizCard[];
  preparation: { ready: number; total: number; startedAt: number } | null;
  vote?: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());
  const [pick, setPick] = useState<number | null>(null);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = preparation ? Math.max(0, Math.floor((now - preparation.startedAt) / 1000)) : 0;
  const one = preparation?.total === 1;
  // Read once by a screen reader: the seconds are left out of the announced text.
  const title = one ? 'Your opponent is preparing for the game' : 'The agents are preparing for the game';
  return <div className="pregame">
    <header className="pregame-status">
      <h2 role="status">{title}</h2>
      <p>
        {preparation && !one && <span>{preparingLabel(preparation)}</span>}
        <span>{one ? 'It is studying its deck' : 'They are studying the decks'}. This can take a couple of minutes.</span>
        {preparation && <span className="pregame-clock" aria-hidden="true">{Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}</span>}
      </p>
      <i className="pregame-bar" aria-hidden="true" />
    </header>
    <div className="pregame-body">
      {players.length > 0 && <section className="pregame-players" aria-label="Players">
        {players.map((player, index) => <div key={index} className="pregame-player">
          <strong>{player.flag && <img src={player.flag.url} alt={player.flag.name} />}{player.name.replace('« ', '«\u00a0').replace(' »', '\u00a0»')}</strong>
          {player.deck && <span>{player.deck}</span>}
          {vote && <button type="button" aria-pressed={pick === index} onClick={() => setPick(index)}>{pick === index ? 'Your pick' : 'Pick to win'}</button>}
        </div>)}
      </section>}
      {cards.length >= CHOICES && <Quiz key={cards.length} cards={cards} />}
    </div>
  </div>;
}
