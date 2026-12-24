import { useEffect, useMemo, useState } from 'react';
import { loadMatchContext, type Job, type MatchContext, type MatchContextPlayer, type MatchContextResponse, type SavedReplay } from './api';

/** One seat of a spectated table: its Engine player id, its deck and, when known, its pilot. */
export type MatchSeat = { playerId: string; deckVersionId: string; pilot: MatchContextPlayer['pilot'] | null };

const record = (value: unknown): Record<string, unknown> => (value && typeof value === 'object' ? value as Record<string, unknown> : {});
const text = (value: unknown) => (typeof value === 'string' ? value : '');

function statePlayerIds(state: unknown): string[] {
  const players = record(state).players;
  return Array.isArray(players) ? players.map((player) => text(record(player).id)).filter(Boolean) : [];
}

/** Replay seats: the recording's participants (player id + deck), else the first frame's players in deck order. */
export function replaySeats(replay: SavedReplay, deckVersionIds: string[]): MatchSeat[] {
  const participants = Array.isArray(replay.metadata.participants) ? replay.metadata.participants.map(record) : [];
  const explicit = participants
    .filter((participant) => text(participant.playerId) && text(participant.deckId))
    .map((participant) => ({
      playerId: text(participant.playerId),
      deckVersionId: text(participant.deckId),
      pilot: text(participant.name) ? { label: text(participant.name), kind: participant.kind === 'human' ? 'human' as const : 'ai' as const } : null,
    }));
  if (explicit.length) return explicit;
  const ids = statePlayerIds(replay.frames[0]?.state);
  return ids.flatMap((playerId, index) => deckVersionIds[index] ? [{ playerId, deckVersionId: deckVersionIds[index], pilot: null }] : []);
}

/** Live seats: the job's decks are in seat order, like the Engine players of the session. */
export function liveSeats(details: Job['details'], playerIds: string[]): MatchSeat[] {
  const decks = details?.deckVersionIds ?? [];
  const humans = new Set(details?.humanPlayerIds ?? []);
  return playerIds.flatMap((playerId, index) => {
    const deckVersionId = decks[index];
    if (!deckVersionId) return [];
    const label = details?.participantNames?.[index] || details?.seats?.[index]?.name || '';
    return [{ playerId, deckVersionId, pilot: label ? { label, kind: humans.has(playerId) ? 'human' as const : 'ai' as const } : null }];
  });
}

/** Contract 2: the server's per-deck context keyed by the seats' Engine player ids. */
export function buildMatchContext(response: MatchContextResponse | null, seats: MatchSeat[]): MatchContext | null {
  if (!response || !seats.length) return null;
  const eventSeats = response.event?.seats ?? [];
  const players: MatchContext['players'] = {};
  seats.forEach((seat, index) => {
    const deck = response.decks[seat.deckVersionId];
    if (!deck) return;
    const fromEvent = eventSeats[index]?.deckVersionId === seat.deckVersionId
      ? eventSeats[index]
      : eventSeats.find((candidate) => candidate.deckVersionId === seat.deckVersionId);
    players[seat.playerId] = {
      ...deck,
      pilot: fromEvent?.pilot ?? seat.pilot ?? { label: 'AI', kind: 'ai' },
      record: fromEvent?.record ?? null,
      rank: fromEvent?.rank ?? null,
      rating: null,
    };
  });
  const favouriteSeats = response.favourite
    ? seats.filter((seat) => seat.deckVersionId === response.favourite?.deckVersionId)
    : [];
  return {
    status: response.status,
    players,
    // A mirror has no favourite seat.
    favourite: response.favourite && favouriteSeats.length === 1
      ? { playerId: favouriteSeats[0].playerId, winRate: response.favourite.winRate, samples: response.favourite.samples, source: response.favourite.source }
      : null,
    event: response.event ? { label: response.event.label, stage: response.event.stage, score: response.event.score } : null,
  };
}

export const MATCH_CONTEXT_DELAYS = [1000, 2000, 4000, 8000, 15000];
const MAX_FAILURES = 3;

/** The server's match context, polled while the analysis is pending (backoff); stops on unmount. */
export function useMatchContextResponse(deckVersionIds: string[], event?: { competition?: string | null; match?: string | null }) {
  const [response, setResponse] = useState<MatchContextResponse | null>(null);
  const key = JSON.stringify([deckVersionIds.filter(Boolean), event?.competition ?? null, event?.match ?? null]);
  useEffect(() => {
    const [decks, competition, match] = JSON.parse(key) as [string[], string | null, string | null];
    setResponse(null);
    if (!decks.length) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let failures = 0;
    const abort = new AbortController();
    const poll = async () => {
      try {
        const value = await loadMatchContext(decks, { competition, match, signal: abort.signal });
        if (!active) return;
        if (!['ready', 'pending', 'unavailable'].includes(value?.status) || !value.decks || typeof value.decks !== 'object') throw new Error('Unexpected match context.');
        setResponse(value);
        if (value.status !== 'pending') return;
      } catch {
        if (!active) return;
        failures += 1;
        if (failures >= MAX_FAILURES) return;
      }
      timer = setTimeout(() => void poll(), MATCH_CONTEXT_DELAYS[Math.min(attempt++, MATCH_CONTEXT_DELAYS.length - 1)]);
    };
    void poll();
    return () => { active = false; abort.abort(); if (timer) clearTimeout(timer); };
  }, [key]);
  return response;
}

/** Spectator views: the context mapped to the seats. */
export function useMatchContext(seats: MatchSeat[], event?: { competition?: string | null; match?: string | null }) {
  const decks = useMemo(() => seats.map((seat) => seat.deckVersionId), [seats]);
  const response = useMatchContextResponse(decks, event);
  return useMemo(() => buildMatchContext(response, seats), [response, seats]);
}
