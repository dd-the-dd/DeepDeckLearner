// Stand-ins for screen capture, canvas and MediaRecorder, for tests.
import { vi } from 'vitest';

import type { SoundGraph } from '@deepdeck/pixi';
import type { RecorderDependencies } from './replay-recorder';

export type FakeTrack = { kind: 'audio' | 'video'; stop: ReturnType<typeof vi.fn>; ended: () => void; addEventListener: (type: string, listener: () => void) => void };

export function fakeTrack(kind: 'audio' | 'video'): FakeTrack {
  const listeners: Array<() => void> = [];
  return {
    kind,
    stop: vi.fn(),
    ended: () => listeners.forEach(listener => listener()),
    addEventListener: (type, listener) => { if (type === 'ended') listeners.push(listener); },
  };
}

export class FakeMediaStream {
  constructor(public tracks: FakeTrack[] = []) {}
  getTracks() { return this.tracks; }
  getVideoTracks() { return this.tracks.filter(track => track.kind === 'video'); }
  getAudioTracks() { return this.tracks.filter(track => track.kind === 'audio'); }
}

export class FakeMediaRecorder {
  static supported = new Set(['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp9']);
  static instances: FakeMediaRecorder[] = [];
  static isTypeSupported(type: string) { return FakeMediaRecorder.supported.has(type); }
  state: 'inactive' | 'recording' = 'inactive';
  private listeners = new Map<string, Array<(event: { data: Blob }) => void>>();
  constructor(public stream: FakeMediaStream, public options: { mimeType: string }) { FakeMediaRecorder.instances.push(this); }
  addEventListener(type: string, listener: (event: { data: Blob }) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  private emit(type: string, data = new Blob()) { (this.listeners.get(type) ?? []).forEach(listener => listener({ data })); }
  start = vi.fn(() => { this.state = 'recording'; });
  stop = vi.fn(() => {
    this.state = 'inactive';
    this.emit('dataavailable', new Blob(['frames'], { type: this.options.mimeType }));
    this.emit('stop');
  });
}

export function fakeEnvironment({ tabAudio = false, graph = null as SoundGraph | null, videoFrameCallback = true } = {}) {
  const videoTrack = fakeTrack('video');
  const tabAudioTrack = fakeTrack('audio');
  const canvasTrack = fakeTrack('video');
  const display = new FakeMediaStream(tabAudio ? [videoTrack, tabAudioTrack] : [videoTrack]);
  const drawImage = vi.fn();
  const context = { fillStyle: '', fillRect: vi.fn(), drawImage };
  const canvas = { width: 0, height: 0, getContext: vi.fn(() => context), captureStream: vi.fn(() => new FakeMediaStream([canvasTrack])) };
  const frameCallbacks: Array<() => void> = [];
  const video = {
    muted: false, playsInline: false, srcObject: null as unknown, videoWidth: 2000, videoHeight: 1000,
    play: vi.fn(async () => undefined), pause: vi.fn(),
    requestVideoFrameCallback: videoFrameCallback ? vi.fn((callback: () => void) => frameCallbacks.push(callback)) : undefined,
    cancelVideoFrameCallback: vi.fn(),
  };
  const animationCallbacks: Array<() => void> = [];
  const getDisplayMedia = vi.fn(async () => display as unknown as MediaStream);
  const dependencies: RecorderDependencies = {
    getDisplayMedia,
    createVideo: () => video as unknown as HTMLVideoElement,
    createCanvas: () => canvas as unknown as HTMLCanvasElement,
    MediaRecorder: FakeMediaRecorder as unknown as typeof MediaRecorder,
    soundGraph: () => graph,
    viewport: () => ({ width: 1000, height: 500 }),
    requestFrame: callback => animationCallbacks.push(callback),
    cancelFrame: vi.fn(),
  };
  /** Runs the next pending frame callback. */
  const nextFrame = () => (videoFrameCallback ? frameCallbacks : animationCallbacks).shift()?.();
  return { dependencies, display, videoTrack, tabAudioTrack, canvasTrack, canvas, context, video, getDisplayMedia, nextFrame, frameCallbacks, animationCallbacks };
}

export function fakeSoundGraph() {
  const audioTrack = fakeTrack('audio');
  const node = { stream: new FakeMediaStream([audioTrack]) };
  const limiter = { connect: vi.fn(), disconnect: vi.fn() };
  const graph = {
    context: { state: 'running', createMediaStreamDestination: vi.fn(() => node) },
    limiter,
  } as unknown as SoundGraph;
  return { graph, node, limiter, audioTrack };
}

export function installMediaStream() {
  vi.stubGlobal('MediaStream', FakeMediaStream);
  FakeMediaRecorder.instances = [];
}
