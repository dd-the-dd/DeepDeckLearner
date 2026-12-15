import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import type { SavedReplay } from './api';
import {
  createReplayRecorder,
  downloadRecording,
  recordingFileName,
  recordingSupported,
  type RecorderDependencies,
  type RecordingFormat,
  type ReplayRecorder as Recorder,
} from './replay-recorder';

export type RecorderPlayback = {
  /** Pauses on a frame. */
  seek: (frame: number) => void;
  /** Plays from the current frame at this speed. */
  play: (speed: number) => void;
};

type Phase = 'idle' | 'setup' | 'preparing' | 'countdown' | 'recording' | 'saving';
/** Time the last frame stays on screen before the recording ends. */
export const END_HOLD_MS = 1500;
const COUNTDOWN_FROM = 3;

/** Deck names for the file name, from the replay's metadata. */
// eslint-disable-next-line react-refresh/only-export-components -- shared with the tests.
export function replayDeckNames(replay: SavedReplay): string[] {
  const metadata = replay.metadata ?? {};
  for (const key of ['deckNames', 'decks']) {
    const value = metadata[key];
    if (Array.isArray(value) && value.length) return value.map(String);
  }
  return [];
}

const nextPaint = () => new Promise<void>(resolve => {
  if (typeof window.requestAnimationFrame !== 'function') { resolve(); return; }
  window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve()));
});

/**
 * "Record video" for the replay player. It records the table only (the
 * element `.pixi-replay-stage` of the enclosing `.pixi-replay`): the browser
 * chrome, the Learner header and this toolbar are cropped away.
 * `focusX` (0..1) moves the 9:16 slice; the director will drive it.
 */
export default function ReplayRecorder({ replay, frameIndex, lastFrame, playback, focusX, dependencies }: {
  replay: SavedReplay;
  frameIndex: number;
  lastFrame: number;
  playback: RecorderPlayback;
  focusX?: number;
  dependencies?: RecorderDependencies;
}) {
  const host = useRef<HTMLDivElement>(null);
  const recorder = useRef<Recorder | null>(null);
  const [phase, setPhase] = useState<Phase>('idle');
  const [format, setFormat] = useState<RecordingFormat>('16:9');
  const [range, setRange] = useState<'current' | 'whole'>('whole');
  const [speed, setSpeed] = useState(1);
  const [focus, setFocus] = useState(0.5);
  const [count, setCount] = useState(COUNTDOWN_FROM);
  const [message, setMessage] = useState('');
  const [stage, setStage] = useState<HTMLElement | null>(null);
  const supported = Boolean(dependencies) || recordingSupported();
  const playbackRef = useRef(playback);
  playbackRef.current = playback;

  const findStage = () => host.current?.closest('.pixi-replay')?.querySelector<HTMLElement>('.pixi-replay-stage') ?? null;

  useEffect(() => {
    if (focusX === undefined) return;
    setFocus(focusX);
  }, [focusX]);
  useEffect(() => { recorder.current?.setFocus(focus); }, [focus]);

  // Mark the table while recording, so the playback dock can step aside.
  useEffect(() => {
    if (phase !== 'recording' || !stage) return;
    stage.dataset.recording = 'true';
    return () => { delete stage.dataset.recording; };
  }, [phase, stage]);

  // Release the capture if the player closes mid-recording.
  useEffect(() => () => { recorder.current?.cancel(); recorder.current = null; }, []);

  const finish = async () => {
    const active = recorder.current;
    if (!active) return;
    recorder.current = null;
    setPhase('saving');
    try {
      const result = await active.stop();
      const name = recordingFileName(replayDeckNames(replay), new Date(replay.createdAtUnixMs), result.extension);
      downloadRecording(result.blob, name);
      setMessage(`Saved ${name}${result.audio === 'none' ? ' (no sound)' : ''}.`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'The video could not be saved.');
    }
    setPhase('idle');
  };
  const finishRef = useRef(finish);
  finishRef.current = finish;

  const goLive = async () => {
    setPhase('recording');
    // Wait until the countdown is gone from the screen before encoding.
    await nextPaint();
    const active = recorder.current;
    if (!active) return;
    try {
      active.start();
      playbackRef.current.play(speed);
    } catch (error) {
      active.cancel();
      recorder.current = null;
      setMessage(error instanceof Error ? error.message : 'The recording could not start.');
      setPhase('idle');
    }
  };
  const goLiveRef = useRef(goLive);
  goLiveRef.current = goLive;

  // The countdown, then recording and playback start together.
  useEffect(() => {
    if (phase !== 'countdown') return;
    if (count <= 0) { void goLiveRef.current(); return; }
    const timer = window.setTimeout(() => setCount(value => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [phase, count]);

  // Stop on its own once the last frame has been shown for a moment.
  useEffect(() => {
    if (phase !== 'recording' || frameIndex < lastFrame) return;
    const timer = window.setTimeout(() => void finishRef.current(), END_HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [phase, frameIndex, lastFrame]);

  const begin = async () => {
    const target = findStage();
    if (!target) { setMessage('The replay table is not on screen.'); return; }
    setMessage('');
    setStage(target);
    setPhase('preparing');
    const session = createReplayRecorder({
      target: () => target,
      format,
      focusX: focus,
      onInterrupted: () => void finishRef.current(),
      ...(dependencies ? { dependencies } : {}),
    });
    recorder.current = session;
    try {
      // Called straight from the click: the browser only allows it after a user gesture.
      await session.prepare();
    } catch (error) {
      recorder.current = null;
      const denied = error instanceof DOMException && error.name === 'NotAllowedError';
      setMessage(denied ? 'Recording cancelled: the tab was not shared.' : error instanceof Error ? error.message : 'The tab could not be captured.');
      setPhase('idle');
      return;
    }
    if (recorder.current !== session) return;
    playbackRef.current.seek(range === 'whole' ? 0 : frameIndex);
    setCount(COUNTDOWN_FROM);
    setPhase('countdown');
  };

  const cancelSetup = () => { setPhase('idle'); };

  return <div className="replay-recorder" ref={host} data-phase={phase}>
    {phase === 'idle' && <>
      <button type="button" onClick={() => { setMessage(''); setPhase('setup'); }} disabled={!supported} title={supported ? undefined : 'This browser cannot record a tab.'}>Record video</button>
      {message && <span className="replay-recorder-message" role="status">{message}</span>}
    </>}
    {(phase === 'setup' || phase === 'preparing') && <div className="replay-recorder-setup" role="dialog" aria-label="Record video">
      <label>Format<select aria-label="Video format" value={format} onChange={event => setFormat(event.target.value as RecordingFormat)}>
        <option value="16:9">16:9 · 1920×1080 (YouTube)</option>
        <option value="9:16">9:16 · 1080×1920 (Shorts)</option>
      </select></label>
      {format === '9:16' && <label>Framing<input aria-label="Horizontal framing" type="range" min="0" max="1" step="0.05" value={focus} onChange={event => setFocus(Number(event.target.value))} /></label>}
      <label>Start<select aria-label="Recording start" value={range} onChange={event => setRange(event.target.value as 'current' | 'whole')}>
        <option value="whole">Whole game</option>
        <option value="current">From frame {frameIndex + 1}</option>
      </select></label>
      <label>Speed<select aria-label="Recording speed" value={speed} onChange={event => setSpeed(Number(event.target.value))}>
        <option value="0.5">0.5×</option><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option>
      </select></label>
      <p>Your browser will ask what to share: pick <b>this tab</b> and allow its audio. Only the table is kept; the video ends with the replay.</p>
      <div className="replay-recorder-actions">
        <button type="button" className="primary" onClick={() => void begin()} disabled={phase === 'preparing'}>{phase === 'preparing' ? 'Waiting for the tab…' : 'Start recording'}</button>
        <button type="button" onClick={cancelSetup} disabled={phase === 'preparing'}>Cancel</button>
      </div>
    </div>}
    {(phase === 'countdown' || phase === 'recording') && <>
      <span className="replay-recorder-live" role="status"><i aria-hidden="true" />{phase === 'countdown' ? 'Get ready' : 'Recording'}</span>
      <button type="button" onClick={() => void finish()}>Stop recording</button>
    </>}
    {phase === 'saving' && <span role="status">Saving the video…</span>}
    {phase === 'countdown' && stage && count > 0 && createPortal(
      <div className="replay-recorder-countdown" aria-live="assertive">{count}</div>, stage,
    )}
  </div>;
}
