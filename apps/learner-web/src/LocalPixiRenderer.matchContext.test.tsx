import { afterEach, expect, test, vi } from "vitest";
import { defineComponent, nextTick } from "vue";

const seen = vi.hoisted(() => ({ props: [] as Array<Record<string, unknown>> }));

vi.mock("@deepdeck/pixi", () => ({
  PixiGame: defineComponent({
    props: { matchContext: { type: Object, default: null }, scene: Object, mode: String },
    setup(props) {
      return () => { seen.props.push({ ...props }); return null; };
    },
  }),
}));

import { mountPixi } from "./LocalPixiRenderer";
import type { MatchContext } from "./api";

const noop = { current: () => {} };
const events = { controls: noop, decision: noop, settled: noop, card: noop, exit: noop, hover: noop, leave: noop, pass: noop, passTurn: noop, player: noop, stack: noop, sequence: noop };
const context: MatchContext = { status: "ready", players: {}, favourite: null, event: null };
const mounted: Array<{ unmount: () => void }> = [];

afterEach(() => { mounted.splice(0).forEach((vue) => vue.unmount()); seen.props = []; });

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
  expect(seen.props.at(-1)?.matchContext).toBeNull();
});
