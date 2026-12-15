import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import ReplayRecorder, { END_HOLD_MS, replayDeckNames } from './ReplayRecorder';
import type { SavedReplay } from './api';
import { FakeMediaRecorder, fakeEnvironment, installMediaStream } from './replay-recorder-fakes';

const replay: SavedReplay = {
  schemaVersion: 'deepdeck-replay/v1', id: 'r1', createdAtUnixMs: new Date(2026, 11, 15).getTime(),
  metadata: { decks: ['Mono Red', 'Dimir Tempo'] }, frames: [{}, {}, {}, {}, {}],
};

let click: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  installMediaStream();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:video'), revokeObjectURL: vi.fn() }));
  click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); click.mockRestore(); });

function Player({ frameIndex, env, playback }: { frameIndex: number; env: ReturnType<typeof fakeEnvironment>; playback: { seek: (frame: number) => void; play: (speed: number) => void } }) {
  return <section className="pixi-replay">
    <div className="pixi-replay-stage" data-testid="stage" />
    <ReplayRecorder replay={replay} frameIndex={frameIndex} lastFrame={4} playback={playback} dependencies={env.dependencies} />
  </section>;
}

/** Lets the 3-2-1 run out, one second at a time, then one paint. */
async function countdown() {
  for (const ms of [1000, 1000, 1000, 100]) await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

async function startRecording(env: ReturnType<typeof fakeEnvironment>, playback: { seek: ReturnType<typeof vi.fn>; play: ReturnType<typeof vi.fn> }, frameIndex = 2) {
  const view = render(<Player frameIndex={frameIndex} env={env} playback={playback} />);
  fireEvent.click(screen.getByRole('button', { name: 'Record video' }));
  expect(screen.getByRole('dialog', { name: 'Record video' })).toHaveTextContent('pick this tab');
  return view;
}

test('whole game: share, countdown, record while playing, stop after the last frame and download', async () => {
  const env = fakeEnvironment();
  const playback = { seek: vi.fn(), play: vi.fn() };
  const view = await startRecording(env, playback);
  fireEvent.change(screen.getByLabelText('Video format'), { target: { value: '9:16' } });
  fireEvent.change(screen.getByLabelText('Recording speed'), { target: { value: '2' } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Start recording' })); });
  expect(env.getDisplayMedia).toHaveBeenCalledTimes(1);
  expect(env.canvas).toMatchObject({ width: 1080, height: 1920 });
  expect(playback.seek).toHaveBeenCalledWith(0);
  // The countdown shows over the table; the setup panel is gone and nothing is encoded yet.
  expect(screen.getByTestId('stage')).toHaveTextContent('3');
  expect(screen.queryByRole('dialog')).toBeNull();
  const [media] = FakeMediaRecorder.instances;
  expect(media.start).not.toHaveBeenCalled();
  await countdown();
  expect(screen.getByTestId('stage')).not.toHaveTextContent('1');
  expect(media.start).toHaveBeenCalled();
  expect(playback.play).toHaveBeenCalledWith(2);
  expect(screen.getByTestId('stage').dataset.recording).toBe('true');
  expect(screen.getByRole('button', { name: 'Stop recording' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Record video' })).toBeNull();

  view.rerender(<Player frameIndex={4} env={env} playback={playback} />);
  await act(async () => { await vi.advanceTimersByTimeAsync(END_HOLD_MS - 100); });
  expect(media.stop).not.toHaveBeenCalled();
  await act(async () => { await vi.advanceTimersByTimeAsync(200); });
  expect(media.stop).toHaveBeenCalled();
  expect(click).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('status')).toHaveTextContent('Saved deepdeck-mono-red-vs-dimir-tempo-2026-12-15.webm (no sound).');
  expect(env.videoTrack.stop).toHaveBeenCalled();
  expect(screen.getByTestId('stage').dataset.recording).toBeUndefined();
});

test('from the current position, the Stop button ends the recording early', async () => {
  const env = fakeEnvironment();
  const playback = { seek: vi.fn(), play: vi.fn() };
  await startRecording(env, playback, 2);
  fireEvent.change(screen.getByLabelText('Recording start'), { target: { value: 'current' } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Start recording' })); });
  expect(playback.seek).toHaveBeenCalledWith(2);
  await countdown();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Stop recording' })); });
  expect(FakeMediaRecorder.instances[0].stop).toHaveBeenCalled();
  expect(click).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Record video' })).toBeVisible();
});

test('refusing to share the tab cancels without playing', async () => {
  const env = fakeEnvironment();
  env.getDisplayMedia.mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'));
  const playback = { seek: vi.fn(), play: vi.fn() };
  await startRecording(env, playback);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Start recording' })); });
  expect(screen.getByRole('status')).toHaveTextContent('the tab was not shared');
  expect(playback.seek).not.toHaveBeenCalled();
  expect(playback.play).not.toHaveBeenCalled();
});

test('closing the player mid-recording releases the capture', async () => {
  const env = fakeEnvironment();
  const playback = { seek: vi.fn(), play: vi.fn() };
  const view = await startRecording(env, playback);
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Start recording' })); });
  view.unmount();
  expect(env.videoTrack.stop).toHaveBeenCalled();
  expect(env.canvasTrack.stop).toHaveBeenCalled();
  expect(click).not.toHaveBeenCalled();
});

test('deck names come from the replay metadata', () => {
  expect(replayDeckNames({ ...replay, metadata: { deckNames: ['A', 'B'], decks: ['x'] } })).toEqual(['A', 'B']);
  expect(replayDeckNames({ ...replay, metadata: {} })).toEqual([]);
});
