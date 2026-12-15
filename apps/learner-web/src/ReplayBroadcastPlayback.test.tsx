import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import LocalPixiReplay from './LocalPixiReplay';
import type { SavedReplay } from './api';

type StageProps = { directorViews?: unknown[]; frameIndex?: number; onPlaybackRate?: (rate: number) => void; onHold?: (ms: number) => void; playbackControls?: import('react').ReactNode };
const seen = vi.hoisted(() => ({ props: null as null | StageProps }));
vi.mock('./LocalPixiRenderer', () => ({ default: (props: StageProps) => {
  seen.props = props;
  return <div>
    <div className="pixi-game-controls">{props.playbackControls}</div>
    <button type="button" onClick={() => props.onPlaybackRate?.(4)}>Director rate 4</button>
    <button type="button" onClick={() => props.onPlaybackRate?.(1)}>Director rate 1</button>
    <button type="button" onClick={() => props.onHold?.(5000)}>Director hold 5 s</button>
  </div>;
} }));
afterEach(() => { cleanup(); vi.useRealTimers(); seen.props = null; });

const replay: SavedReplay = {
  schemaVersion: 'deepdeck-replay/v1', id: 'directed', createdAtUnixMs: 1, metadata: {},
  frames: Array.from({ length: 10 }, (_, index) => ({ state: { turnNumber: index + 1, players: [] } })),
};

function Player() {
  const [frame, setFrame] = useState(0);
  return <LocalPixiReplay deckVersionIds={[]} frameIndex={frame} onFrameIndexChange={setFrame} replay={replay} />;
}
const frame = () => screen.getByRole('slider', { name: 'Replay frame' });

test('the director receives every frame once and the shown frame index', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<Player />);
  await act(async () => {});
  const views = seen.props?.directorViews;
  expect(views).toHaveLength(10);
  expect(seen.props?.frameIndex).toBe(0);
  await act(async () => { await vi.advanceTimersByTimeAsync(700); });
  expect(seen.props?.frameIndex).toBe(1);
  expect(seen.props?.directorViews).toBe(views);
});

test('the director rate speeds the replay timer up: 700 / (speed x rate)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<Player />);
  await act(async () => {});
  fireEvent.click(screen.getByRole('button', { name: 'Director rate 4' }));
  await act(async () => { await vi.advanceTimersByTimeAsync(180); });
  expect(frame()).toHaveValue('1');
  fireEvent.change(screen.getByRole('combobox', { name: 'Replay speed' }), { target: { value: '2' } });
  await act(async () => { await vi.advanceTimersByTimeAsync(90); });
  expect(frame()).toHaveValue('2');
  fireEvent.click(screen.getByRole('button', { name: 'Director rate 1' }));
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(frame()).toHaveValue('2');
  await act(async () => { await vi.advanceTimersByTimeAsync(60); });
  expect(frame()).toHaveValue('3');
});

test('a director hold pauses automatic playback for that long', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<Player />);
  await act(async () => {});
  fireEvent.click(screen.getByRole('button', { name: 'Director hold 5 s' }));
  await act(async () => { await vi.advanceTimersByTimeAsync(4800); });
  expect(frame()).toHaveValue('0');
  await act(async () => { await vi.advanceTimersByTimeAsync(300); });
  expect(frame()).toHaveValue('1');
});
