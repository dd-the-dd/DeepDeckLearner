// Records the replay table as a video file in the browser: the tab is captured
// with getDisplayMedia, cropped to the table every frame on a canvas, and the
// canvas stream is encoded with MediaRecorder.
import type { SoundGraph } from '@deepdeck/pixi';
// The engine module alone (the same instance the table uses), not the whole table.
import { currentSoundGraph } from '../../../external/deepdeck-pixi/src/helpers/audio/audioEngine.mjs';

export type RecordingFormat = '16:9' | '9:16';
export const RECORDING_SIZES: Record<RecordingFormat, { width: number; height: number }> = {
  '16:9': { width: 1920, height: 1080 },
  '9:16': { width: 1080, height: 1920 },
};
export const RECORDING_FPS = 60;
export const LETTERBOX_COLOR = '#0b0d12';

type Box = { x: number; y: number; width: number; height: number };
type Size = { width: number; height: number };
export type DrawPlan = { sx: number; sy: number; sw: number; sh: number; dx: number; dy: number; dw: number; dh: number };

/**
 * Where to read the table in the captured frame and where to draw it.
 * `element` is the table's bounding box in CSS pixels, `viewport` the tab's
 * size in CSS pixels, `video` the captured frame in device pixels.
 * 16:9 keeps the whole table (letterboxed when its shape differs); 9:16 crops
 * a full-height slice whose centre follows `focusX` (0 = left edge, 1 = right).
 */
export function cropPlan(element: Box, viewport: Size, video: Size, output: Size, format: RecordingFormat, focusX = 0.5): DrawPlan | null {
  if (!viewport.width || !viewport.height || !video.width || !video.height) return null;
  const scaleX = video.width / viewport.width;
  const scaleY = video.height / viewport.height;
  // The visible part of the table only: a scrolled-off piece is not in the frame.
  const left = Math.max(0, element.x * scaleX);
  const top = Math.max(0, element.y * scaleY);
  const right = Math.min(video.width, (element.x + element.width) * scaleX);
  const bottom = Math.min(video.height, (element.y + element.height) * scaleY);
  const source = { x: left, y: top, width: right - left, height: bottom - top };
  if (source.width <= 0 || source.height <= 0) return null;
  const outputRatio = output.width / output.height;
  const sourceRatio = source.width / source.height;
  if (format === '9:16') {
    // Cover: the slice is as tall as the table (or as wide, if the table is narrower still).
    let sw = source.width;
    let sh = source.height;
    if (sourceRatio > outputRatio) sw = sh * outputRatio; else sh = sw / outputRatio;
    const focus = Math.min(1, Math.max(0, Number.isFinite(focusX) ? focusX : 0.5));
    const sx = source.x + Math.min(source.width - sw, Math.max(0, focus * source.width - sw / 2));
    const sy = source.y + (source.height - sh) / 2;
    return { sx, sy, sw, sh, dx: 0, dy: 0, dw: output.width, dh: output.height };
  }
  // Contain: the whole table, centred.
  const scale = Math.min(output.width / source.width, output.height / source.height);
  const dw = source.width * scale;
  const dh = source.height * scale;
  return {
    sx: source.x, sy: source.y, sw: source.width, sh: source.height,
    dx: (output.width - dw) / 2, dy: (output.height - dh) / 2, dw, dh,
  };
}

const WITH_AUDIO = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm', 'video/mp4;codecs=avc1,mp4a.40.2', 'video/mp4'];
const VIDEO_ONLY = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm', 'video/mp4;codecs=avc1', 'video/mp4'];

/** The best container the browser can encode: VP9 WebM, then VP8, then MP4. */
export function pickMimeType(isTypeSupported: (type: string) => boolean, withAudio: boolean): string | null {
  return (withAudio ? WITH_AUDIO : VIDEO_ONLY).find(type => {
    try { return isTypeSupported(type); } catch { return false; }
  }) ?? null;
}

export function extensionFor(mimeType: string): 'webm' | 'mp4' {
  return mimeType.startsWith('video/mp4') ? 'mp4' : 'webm';
}

const slug = (value: string) => value.normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase()
  .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);

/** `deepdeck-<deckA>-vs-<deckB>-<yyyy-mm-dd>.<ext>` */
export function recordingFileName(deckNames: string[], date: Date, extension: string): string {
  const [first, second] = [0, 1].map(index => slug(deckNames[index] ?? '') || `deck-${index + 1}`);
  const day = Number.isNaN(date.getTime()) ? new Date() : date;
  const pad = (value: number) => String(value).padStart(2, '0');
  return `deepdeck-${first}-vs-${second}-${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}.${extension}`;
}

type VideoLike = HTMLVideoElement & { requestVideoFrameCallback?: (callback: () => void) => number; cancelVideoFrameCallback?: (handle: number) => void };

export type RecorderDependencies = {
  getDisplayMedia: (options: DisplayMediaStreamOptions & Record<string, unknown>) => Promise<MediaStream>;
  createVideo: () => VideoLike;
  createCanvas: () => HTMLCanvasElement;
  MediaRecorder: typeof MediaRecorder;
  soundGraph: () => SoundGraph | null;
  viewport: () => Size;
  requestFrame: (callback: () => void) => number;
  cancelFrame: (handle: number) => void;
};

export const browserDependencies = (): RecorderDependencies => ({
  getDisplayMedia: options => navigator.mediaDevices.getDisplayMedia(options),
  createVideo: () => document.createElement('video') as VideoLike,
  createCanvas: () => document.createElement('canvas'),
  MediaRecorder: window.MediaRecorder,
  soundGraph: currentSoundGraph,
  viewport: () => ({ width: window.innerWidth, height: window.innerHeight }),
  requestFrame: callback => window.requestAnimationFrame(callback),
  cancelFrame: handle => window.cancelAnimationFrame(handle),
});

/** True when this browser has every piece the recorder needs. */
export function recordingSupported(): boolean {
  return typeof navigator !== 'undefined' && typeof navigator.mediaDevices?.getDisplayMedia === 'function'
    && typeof window.MediaRecorder === 'function'
    && typeof HTMLCanvasElement !== 'undefined' && typeof HTMLCanvasElement.prototype.captureStream === 'function';
}

export const DISPLAY_MEDIA_OPTIONS = {
  video: { displaySurface: 'browser', frameRate: RECORDING_FPS },
  audio: true,
  preferCurrentTab: true,
  selfBrowserSurface: 'include',
  surfaceSwitching: 'exclude',
} as const;

export type RecordingResult = { blob: Blob; mimeType: string; extension: 'webm' | 'mp4'; audio: 'tab' | 'mix' | 'none' };

export type ReplayRecorder = {
  /** Asks for the tab (call it from a click) and starts drawing; nothing is encoded yet. */
  prepare(): Promise<void>;
  /** Starts encoding. */
  start(): void;
  /** Ends the recording and resolves with the file. */
  stop(): Promise<RecordingResult>;
  /** Releases everything without producing a file. */
  cancel(): void;
  /** 9:16 only: the horizontal centre of the slice, 0..1 of the table's width. */
  setFocus(xRatio: number): void;
  readonly audio: 'tab' | 'mix' | 'none';
  readonly mimeType: string;
};

/**
 * One recording session. `onInterrupted` fires when the user stops sharing
 * from the browser's own bar: the caller then calls stop() to keep the file.
 */
export function createReplayRecorder({ target, format, focusX = 0.5, onInterrupted, dependencies = browserDependencies() }: {
  target: () => Element | null;
  format: RecordingFormat;
  focusX?: number;
  onInterrupted?: () => void;
  dependencies?: RecorderDependencies;
}): ReplayRecorder {
  const deps = dependencies;
  const output = RECORDING_SIZES[format];
  let focus = focusX;
  let display: MediaStream | null = null;
  let canvasStream: MediaStream | null = null;
  let video: VideoLike | null = null;
  let recorder: MediaRecorder | null = null;
  let tap: { graph: SoundGraph; node: MediaStreamAudioDestinationNode } | null = null;
  let frameHandle: { kind: 'video' | 'animation'; id: number } | null = null;
  let released = false;
  let audio: 'tab' | 'mix' | 'none' = 'none';
  let mimeType = '';
  const chunks: Blob[] = [];

  const release = () => {
    if (released) return;
    released = true;
    if (frameHandle?.kind === 'video') video?.cancelVideoFrameCallback?.(frameHandle.id);
    else if (frameHandle) deps.cancelFrame(frameHandle.id);
    frameHandle = null;
    for (const track of [...(display?.getTracks() ?? []), ...(canvasStream?.getTracks() ?? [])]) track.stop();
    if (tap) {
      try { tap.graph.limiter.disconnect(tap.node); } catch { /* Already disconnected. */ }
      tap.node.stream.getTracks().forEach(track => track.stop());
      tap = null;
    }
    if (video) { video.pause(); video.srcObject = null; }
  };

  const draw = (context: CanvasRenderingContext2D) => {
    const element = target();
    if (!video || !element) return;
    const box = element.getBoundingClientRect();
    const plan = cropPlan(box, deps.viewport(), { width: video.videoWidth, height: video.videoHeight }, output, format, focus);
    context.fillStyle = LETTERBOX_COLOR;
    context.fillRect(0, 0, output.width, output.height);
    if (plan) context.drawImage(video, plan.sx, plan.sy, plan.sw, plan.sh, plan.dx, plan.dy, plan.dw, plan.dh);
  };

  const loop = (context: CanvasRenderingContext2D) => {
    if (released || !video) return;
    draw(context);
    const next = () => loop(context);
    frameHandle = typeof video.requestVideoFrameCallback === 'function'
      ? { kind: 'video', id: video.requestVideoFrameCallback(next) }
      : { kind: 'animation', id: deps.requestFrame(next) };
  };

  return {
    get audio() { return audio; },
    get mimeType() { return mimeType; },
    setFocus(xRatio: number) { if (Number.isFinite(xRatio)) focus = Math.min(1, Math.max(0, xRatio)); },
    async prepare() {
      display = await deps.getDisplayMedia({ ...DISPLAY_MEDIA_OPTIONS });
      try {
        const [videoTrack] = display.getVideoTracks();
        if (!videoTrack) throw new Error('The shared screen has no video.');
        videoTrack.addEventListener('ended', () => onInterrupted?.());
        const canvas = deps.createCanvas();
        canvas.width = output.width;
        canvas.height = output.height;
        const context = canvas.getContext('2d');
        if (!context) throw new Error('This browser cannot draw the video frames.');
        video = deps.createVideo();
        video.muted = true;
        video.playsInline = true;
        video.srcObject = new MediaStream([videoTrack]);
        await video.play();
        loop(context);
        canvasStream = canvas.captureStream(RECORDING_FPS);
        // Tab audio already contains the table's sound; otherwise tap the mix directly.
        let audioTracks = display.getAudioTracks();
        if (audioTracks.length) audio = 'tab';
        else {
          const graph = deps.soundGraph();
          if (graph && graph.context.state !== 'closed' && typeof graph.context.createMediaStreamDestination === 'function') {
            const node = graph.context.createMediaStreamDestination();
            graph.limiter.connect(node);
            tap = { graph, node };
            audioTracks = node.stream.getAudioTracks();
            audio = audioTracks.length ? 'mix' : 'none';
          }
        }
        const stream = new MediaStream([...canvasStream.getVideoTracks(), ...audioTracks]);
        const picked = pickMimeType(type => deps.MediaRecorder.isTypeSupported(type), audioTracks.length > 0);
        if (!picked) throw new Error('This browser cannot encode WebM or MP4 video.');
        mimeType = picked;
        recorder = new deps.MediaRecorder(stream, { mimeType, videoBitsPerSecond: 12_000_000, audioBitsPerSecond: 192_000 });
        recorder.addEventListener('dataavailable', event => { if (event.data.size) chunks.push(event.data); });
      } catch (error) {
        release();
        throw error;
      }
    },
    start() {
      if (!recorder || released) throw new Error('The recording is not ready.');
      if (recorder.state === 'inactive') recorder.start(1000);
    },
    stop() {
      const active = recorder;
      if (!active || active.state === 'inactive') {
        release();
        return Promise.reject(new Error('Nothing was recorded.'));
      }
      return new Promise<RecordingResult>((resolve, reject) => {
        active.addEventListener('stop', () => {
          release();
          if (!chunks.length) { reject(new Error('Nothing was recorded.')); return; }
          resolve({ blob: new Blob(chunks, { type: mimeType }), mimeType, extension: extensionFor(mimeType), audio });
        }, { once: true });
        active.stop();
      });
    },
    cancel() {
      if (recorder && recorder.state !== 'inactive') {
        try { recorder.stop(); } catch { /* Already stopped. */ }
      }
      release();
    },
  };
}

/** Saves the file through a temporary link. */
export function downloadRecording(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
