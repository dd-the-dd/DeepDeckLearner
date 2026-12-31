import * as pixi from '@deepdeck/pixi';
import { loadSavedReplay, type DeckPresentation } from './api';
import { loadDeckPresentation, replayFrameView } from './LocalPixiReplay';

/** What the replay player shows for a saved match: every table state and the cards' art. The
 * server then keeps only the fields the site needs. */
export async function siteReplayView(modelId: string, replayId: string, deckIds: string[]): Promise<{ states: unknown[]; cardCatalog: Record<string, unknown> }> {
  const [replay, ...decks] = await Promise.all([loadSavedReplay(modelId, replayId), ...deckIds.map(loadDeckPresentation)]);
  const { gameSessionCardCatalogFromDeckSelections: catalog } = pixi as unknown as { gameSessionCardCatalogFromDeckSelections: (selections: DeckPresentation[]) => Record<string, unknown> };
  return {
    states: replay.frames.flatMap((_, index) => replayFrameView(replay, index)?.state ?? []),
    cardCatalog: { ...catalog(decks), ...replay.cardCatalog },
  };
}
