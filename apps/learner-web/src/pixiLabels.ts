// From source, like the label tests: test files mock the "@deepdeck/pixi" package.
import { pixiLabelsEn } from "../../../external/deepdeck-pixi/src/helpers/PixiLabelsEn.mjs";

// Text the Pixi table shows, in the app's language: DeepDeck Pixi's English
// (`pixiLabelsEn`, every key of its French defaults, the broadcast group
// included), with the Learner's own exit and its diagnostic hints hidden.
export const PIXI_LABELS = {
  ...pixiLabelsEn,
  exitToMenu: "Back to lab",
  liveHint: "",
  prototypeHint: "",
  replayHint: "",
} as const;
