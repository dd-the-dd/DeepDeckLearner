import { afterEach, expect, test, vi } from "vitest";
import { defineComponent, nextTick } from "vue";

const seen = vi.hoisted(() => ({ props: [] as Array<Record<string, unknown>>, stage: null as null | { emit: (event: string, value: unknown) => void }, game: null as null | { emit: (event: string, value: unknown) => void } }));

vi.mock("@deepdeck/pixi", () => ({
  PixiGame: defineComponent({
    name: "PixiGame",
    props: { activity: { type: Object, default: null }, matchContext: { type: Object, default: null }, scene: Object, mode: String, sound: { type: Object, default: null } },
    emits: ["sound-state"],
    setup(props, { emit }) {
      seen.game = { emit: (event, value) => emit(event as "sound-state", value) };
      return () => { seen.props.push({ component: "PixiGame", ...props }); return null; };
    },
  }),
  PixiBroadcastStage: defineComponent({
    name: "PixiBroadcastStage",
    props: { activity: { type: Object, default: null }, labels: Object, matchContext: { type: Object, default: null }, scene: Object, scenes: Array, frameIndex: Number, playing: Boolean, settings: [String, Object], sound: { type: Object, default: null } },
    emits: ["hold", "update:playbackRate", "broadcast-cue"],
    setup(props, { attrs, emit }) {
      seen.stage = { emit: (event, value) => emit(event as "hold", value) };
      return () => { seen.props.push({ component: "PixiBroadcastStage", ...props, mode: attrs.mode }); return null; };
    },
  }),
}));

import { mountPixi } from "./LocalPixiRenderer";
import type { MatchContext } from "./api";

const noop = { current: () => {} };
const events = { controls: noop, decision: noop, settled: noop, card: noop, exit: noop, hover: noop, leave: noop, pass: noop, passTurn: noop, player: noop, stack: noop, sequence: noop };
const context: MatchContext = { status: "ready", players: {}, favourite: null, event: null };
const mounted: Array<{ unmount: () => void }> = [];

afterEach(() => { mounted.splice(0).forEach((vue) => vue.unmount()); seen.props = []; seen.stage = null; seen.game = null; });

test("both tables get the host's sound and report its state; without it they stay silent", async () => {
  const state = vi.fn();
  const sound = { settings: { enabled: true, theme: "auto" }, layer: "calm", signal: null, decks: null, gameKey: "g", resetKey: "g:0" };
  for (const mode of ["play", "replay"] as const) {
    const table = mountPixi(document.createElement("div"), {}, { ...events, soundState: { current: state } } as never, mode);
    mounted.push(table.vue);
    expect(seen.props.at(-1)?.sound).toBeNull();
    table.currentSound.value = sound as never;
    await nextTick();
    expect(seen.props.at(-1)?.sound).toEqual(sound);
  }
  seen.game?.emit("sound-state", { running: true, needsGesture: false, error: "", theme: "tides" });
  expect(state).toHaveBeenCalledWith({ running: true, needsGesture: false, error: "", theme: "tides" });
});

test("both tables get who the game waits for, and nothing until the host says so", async () => {
  const activity = { phase: "computing" as const, startedAtUnixMs: 7, elapsedMs: 900 };
  for (const mode of ["play", "replay"] as const) {
    const table = mountPixi(document.createElement("div"), {}, events as never, mode);
    mounted.push(table.vue);
    expect(seen.props.at(-1)?.activity).toBeNull();
    table.currentActivity.value = activity;
    await nextTick();
    expect(seen.props.at(-1)?.activity).toEqual(activity);
  }
});

test("spectator tables pass the match context to Pixi, player tables never do", async () => {
  const replay = mountPixi(document.createElement("div"), {}, events as never, "replay");
  mounted.push(replay.vue);
  expect(seen.props.at(-1)?.matchContext).toBeNull();
  replay.currentMatchContext.value = context;
  await nextTick();
  expect(seen.props.at(-1)?.matchContext).toEqual(context);

  const play = mountPixi(document.createElement("div"), {}, events as never, "play");
  mounted.push(play.vue);
  play.currentMatchContext.value = context;
  await nextTick();
  expect(seen.props.at(-1)?.mode).toBe("play");
  expect(seen.props.at(-1)?.component).toBe("PixiGame");
  expect(seen.props.at(-1)?.matchContext).toBeNull();
});

test("spectator tables render the broadcast stage with the director's scenes, frame and settings", async () => {
  const rate = vi.fn();
  const hold = vi.fn();
  const replay = mountPixi(document.createElement("div"), { id: "rich" }, { ...events, playbackRate: { current: rate }, hold: { current: hold } } as never, "replay");
  mounted.push(replay.vue);
  // The default is the plain spectator table: no scenes, the spectator preset.
  expect(seen.props.at(-1)).toMatchObject({ component: "PixiBroadcastStage", mode: "replay", scene: { id: "rich" }, scenes: null, frameIndex: 0, settings: "spectator" });
  const scenes = [{ id: "f0" }, { id: "f1" }];
  replay.currentStage.value = { scenes, frameIndex: 1, playing: true, settings: { preset: "broadcast", casters: false } };
  await nextTick();
  expect(seen.props.at(-1)).toMatchObject({ scenes, frameIndex: 1, settings: { preset: "broadcast", casters: false } });
  seen.stage?.emit("update:playbackRate", 3);
  seen.stage?.emit("hold", 7000);
  expect(rate).toHaveBeenCalledWith(3);
  expect(hold).toHaveBeenCalledWith(7000);
});

test("a replay table mounts with the director's frames already there, so frame 0's intro plays", () => {
  const scenes = [{ id: "f0" }];
  const replay = mountPixi(document.createElement("div"), {}, events as never, "replay", { scenes, frameIndex: 0, playing: true, settings: "broadcast" });
  mounted.push(replay.vue);
  expect(seen.props[0]).toMatchObject({ component: "PixiBroadcastStage", scenes, settings: "broadcast" });
});

test("the broadcast stage receives the English labels as a prop, for the table and the director", () => {
  const replay = mountPixi(document.createElement("div"), {}, events as never, "replay");
  mounted.push(replay.vue);
  const labels = seen.props.at(-1)?.labels as { broadcast?: { fastForward?: string }; story?: { title?: string } } | undefined;
  expect(labels?.broadcast?.fastForward).toMatch(/^Fast-forward/);
  expect(labels?.story?.title).toBeTruthy();
  expect(labels?.story?.title).not.toMatch(/récit/i);
});
