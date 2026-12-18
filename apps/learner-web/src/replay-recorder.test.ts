import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { createSoundGraph, currentSoundGraph, disposeSoundGraph } from '../../../external/deepdeck-pixi/src/helpers/audio/audioEngine.mjs';
import { createFakeAudioContext } from './fake-audio-context';
import { createReplayRecorder, cropPlan, DISPLAY_MEDIA_OPTIONS, extensionFor, pickMimeType, recordingFileName, RECORDING_SIZES } from './replay-recorder';
import { FakeMediaRecorder, fakeEnvironment, fakeSoundGraph, installMediaStream } from './replay-recorder-fakes';

beforeEach(installMediaStream);
afterEach(() => { vi.unstubAllGlobals(); FakeMediaRecorder.supported = new Set(['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp9']); });

const viewport = { width: 1000, height: 500 };
const video = { width: 2000, height: 1000 }; // a 2× device pixel ratio

test('16:9 keeps the whole table, scaled to device pixels and letterboxed when its shape differs', () => {
  const plan = cropPlan({ x: 100, y: 50, width: 800, height: 400 }, viewport, video, RECORDING_SIZES['16:9'], '16:9');
  // The 2:1 table sits centred with bars above and below.
  expect(plan).toEqual({ sx: 200, sy: 100, sw: 1600, sh: 800, dx: 0, dy: 60, dw: 1920, dh: 960 });
});

test('9:16 crops a full-height slice that follows the focus and stays inside the table', () => {
  const table = { x: 0, y: 0, width: 1000, height: 500 };
  const output = RECORDING_SIZES['9:16'];
  const centre = cropPlan(table, viewport, video, output, '9:16', 0.5)!;
  expect(centre.sh).toBe(1000);
  expect(centre.sw).toBeCloseTo(562.5);
  expect(centre.sx).toBeCloseTo(1000 - 562.5 / 2);
  expect(centre).toMatchObject({ dx: 0, dy: 0, dw: 1080, dh: 1920 });
  expect(cropPlan(table, viewport, video, output, '9:16', 0)!.sx).toBe(0);
  expect(cropPlan(table, viewport, video, output, '9:16', 1)!.sx).toBeCloseTo(2000 - 562.5);
  expect(cropPlan(table, viewport, video, output, '9:16', 7)!.sx).toBeCloseTo(2000 - 562.5);
  expect(cropPlan(table, viewport, video, output, '9:16', 0.25)!.sx).toBeCloseTo(500 - 562.5 / 2);
});

test('only the visible part of the table is read, and nothing when it is off screen or the frame is empty', () => {
  expect(cropPlan({ x: -100, y: 0, width: 600, height: 500 }, viewport, video, RECORDING_SIZES['16:9'], '16:9')).toMatchObject({ sx: 0, sw: 1000 });
  expect(cropPlan({ x: 0, y: 600, width: 100, height: 100 }, viewport, video, RECORDING_SIZES['16:9'], '16:9')).toBeNull();
  expect(cropPlan({ x: 0, y: 0, width: 100, height: 100 }, viewport, { width: 0, height: 0 }, RECORDING_SIZES['16:9'], '16:9')).toBeNull();
});

test('the container prefers VP9, then VP8, then WebM, then MP4, with or without sound', () => {
  const only = (...types: string[]) => (type: string) => types.includes(type);
  expect(pickMimeType(only('video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus'), true)).toBe('video/webm;codecs=vp9,opus');
  expect(pickMimeType(only('video/webm;codecs=vp8,opus', 'video/mp4'), true)).toBe('video/webm;codecs=vp8,opus');
  expect(pickMimeType(only('video/mp4'), true)).toBe('video/mp4');
  expect(pickMimeType(only('video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8'), false)).toBe('video/webm;codecs=vp8');
  expect(pickMimeType(() => { throw new Error('unsupported query'); }, true)).toBeNull();
  expect(extensionFor('video/mp4')).toBe('mp4');
  expect(extensionFor('video/webm;codecs=vp9,opus')).toBe('webm');
});

test('the file is named after both decks and the replay date', () => {
  expect(recordingFileName(['Mono-Red Prowess', 'Dimir Tempo (v3)'], new Date(2026, 11, 15), 'webm')).toBe('deepdeck-mono-red-prowess-vs-dimir-tempo-v3-2026-12-15.webm');
  expect(recordingFileName(['Élan Vital'], new Date(2026, 0, 2), 'mp4')).toBe('deepdeck-elan-vital-vs-deck-2-2026-01-02.mp4');
});

test('a recording asks for this tab, crops each video frame, and stops every track when done', async () => {
  const env = fakeEnvironment();
  const sound = fakeSoundGraph();
  env.dependencies.soundGraph = () => sound.graph;
  const target = { getBoundingClientRect: () => ({ x: 0, y: 0, width: 1000, height: 500 }) } as unknown as Element;
  const recorder = createReplayRecorder({ target: () => target, format: '9:16', dependencies: env.dependencies });
  await recorder.prepare();
  expect(env.getDisplayMedia).toHaveBeenCalledWith(expect.objectContaining({ ...DISPLAY_MEDIA_OPTIONS }));
  expect(env.canvas).toMatchObject({ width: 1080, height: 1920 });
  expect(env.canvas.captureStream).toHaveBeenCalledWith(60);
  // No tab audio: the table's own mix is tapped after the limiter.
  expect(sound.limiter.connect).toHaveBeenCalledWith(sound.node);
  expect(recorder.audio).toBe('mix');
  const [media] = FakeMediaRecorder.instances;
  expect(media.options.mimeType).toBe('video/webm;codecs=vp9,opus');
  expect(media.stream.getAudioTracks()).toEqual([sound.audioTrack]);
  // The first frame is drawn at once; later ones on each new video frame.
  expect(env.context.drawImage).toHaveBeenCalledTimes(1);
  recorder.setFocus(0);
  env.nextFrame();
  expect(env.context.drawImage).toHaveBeenLastCalledWith(env.video, 0, 0, 562.5, 1000, 0, 0, 1080, 1920);
  expect(media.start).not.toHaveBeenCalled();
  recorder.start();
  expect(media.start).toHaveBeenCalledWith(1000);
  const result = await recorder.stop();
  expect(result).toMatchObject({ mimeType: 'video/webm;codecs=vp9,opus', extension: 'webm', audio: 'mix' });
  expect(result.blob.size).toBe('frames'.length);
  expect(env.videoTrack.stop).toHaveBeenCalled();
  expect(env.canvasTrack.stop).toHaveBeenCalled();
  expect(sound.audioTrack.stop).toHaveBeenCalled();
  expect(sound.limiter.disconnect).toHaveBeenCalledWith(sound.node);
  expect(env.video.cancelVideoFrameCallback).toHaveBeenCalled();
  // No more drawing once released.
  const drawn = env.context.drawImage.mock.calls.length;
  env.nextFrame();
  expect(env.context.drawImage).toHaveBeenCalledTimes(drawn);
});

test('shared tab audio is used as is, without tapping the mix twice', async () => {
  const env = fakeEnvironment({ tabAudio: true, videoFrameCallback: false });
  const sound = fakeSoundGraph();
  env.dependencies.soundGraph = () => sound.graph;
  const recorder = createReplayRecorder({ target: () => null, format: '16:9', dependencies: env.dependencies });
  await recorder.prepare();
  expect(recorder.audio).toBe('tab');
  expect(sound.limiter.connect).not.toHaveBeenCalled();
  expect(FakeMediaRecorder.instances[0].stream.getAudioTracks()).toEqual([env.tabAudioTrack]);
  // Without requestVideoFrameCallback, animation frames drive the drawing.
  expect(env.animationCallbacks).toHaveLength(1);
  recorder.cancel();
  expect(env.tabAudioTrack.stop).toHaveBeenCalled();
  expect(env.dependencies.cancelFrame).toHaveBeenCalled();
});

test('without any sound the video-only container is chosen', async () => {
  const env = fakeEnvironment();
  const recorder = createReplayRecorder({ target: () => null, format: '16:9', dependencies: env.dependencies });
  await recorder.prepare();
  expect(recorder.audio).toBe('none');
  expect(FakeMediaRecorder.instances[0].options.mimeType).toBe('video/webm;codecs=vp9');
  recorder.cancel();
});

test('a failure after the tab was shared releases the capture', async () => {
  FakeMediaRecorder.supported = new Set();
  const env = fakeEnvironment();
  const recorder = createReplayRecorder({ target: () => null, format: '16:9', dependencies: env.dependencies });
  await expect(recorder.prepare()).rejects.toThrow('cannot encode');
  expect(env.videoTrack.stop).toHaveBeenCalled();
  expect(env.canvasTrack.stop).toHaveBeenCalled();
});

test('stopping the share from the browser bar is reported', async () => {
  const env = fakeEnvironment();
  const onInterrupted = vi.fn();
  const recorder = createReplayRecorder({ target: () => null, format: '16:9', onInterrupted, dependencies: env.dependencies });
  await recorder.prepare();
  env.videoTrack.ended();
  expect(onInterrupted).toHaveBeenCalled();
  recorder.cancel();
});

test('the live sound graph is offered to the recorder until it is disposed', () => {
  const graph = createSoundGraph(createFakeAudioContext() as unknown as AudioContext);
  expect(currentSoundGraph()).toBe(graph);
  disposeSoundGraph(graph);
  expect(currentSoundGraph()).toBeNull();
});
