/* eslint-disable @typescript-eslint/no-explicit-any -- the Engine's view is versioned JSON. */
import { useEffect, useRef, useState, type ReactNode } from "react";

import { opponentPlays, type OpponentPlay, type PlayCard } from "./opponentPlays";

/** Each play stays at least this long, as long as the computer waits between two of them. */
const PLAY_MS = 1_200;
/** Behind by many plays (a long chain of triggers): catch up. */
const BUSY_MS = 500;
/** The last play stays until it has been read. */
const LAST_MS = 5_000;

/** The computer's plays, one after the other, beside the table. It never blocks a click. */
export default function OpponentPlayPanel({ sessionId, state, cardById, image }: {
  sessionId: string;
  state: any;
  cardById: (id: string) => PlayCard | null;
  image: (card: PlayCard) => ReactNode;
}) {
  const [queue, setQueue] = useState<OpponentPlay[]>([]);
  const cursor = useRef({ sessionId: "", sequence: 0 });
  useEffect(() => {
    const latest = (state?.events ?? []).reduce((highest: number, event: any) => Math.max(highest, Number(event?.sequence ?? 0)), 0);
    if (cursor.current.sessionId !== sessionId) {
      cursor.current = { sessionId, sequence: latest };
      setQueue([]);
      return;
    }
    // The next game of the match counts its events from the start again.
    if (latest < cursor.current.sequence) cursor.current.sequence = 0;
    const plays = opponentPlays(state, cursor.current.sequence, cardById);
    cursor.current.sequence = latest;
    if (plays.length) setQueue(current => [...current, ...plays]);
  }, [cardById, sessionId, state]);
  const waiting = queue.length - 1;
  const play = queue[0];
  useEffect(() => {
    if (!play) return;
    const timer = window.setTimeout(() => setQueue(current => current.slice(1)), waiting > 5 ? BUSY_MS : waiting > 0 ? PLAY_MS : LAST_MS);
    return () => window.clearTimeout(timer);
  }, [play, waiting]);
  if (!play) return null;
  const names = (cards: PlayCard[]) => cards.map(card => card.name).join(", ");
  return <aside className="opponent-play" role="status" aria-label="Opponent's play">
    <p><b>{play.player}</b> {play.text} <strong>{names(play.cards)}</strong></p>
    <div className={`opponent-play-cards${play.cards.length > 1 ? " several" : ""}`} aria-hidden="true">
      {play.cards.slice(0, 6).map(card => <div key={card.id}>{image(card)}</div>)}
    </div>
    {play.targets.length > 0 && <>
      <p className="opponent-play-target">Targets <strong>{names(play.targets)}</strong></p>
      <div className="opponent-play-targets" aria-hidden="true">{play.targets.filter(card => card.imageUrl).slice(0, 4).map(card => <div key={card.id}>{image(card)}</div>)}</div>
    </>}
  </aside>;
}
