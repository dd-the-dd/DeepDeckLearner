import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import DeckPlaybookStatus from './DeckPlaybookStatus';
import * as api from './api';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), loadDeckPlaybookStatus: vi.fn(), checkDeckPlaybook: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

test('reads the status without the Engine and checks the rules on demand', async () => {
  vi.mocked(api.loadDeckPlaybookStatus).mockResolvedValue({ deckId: 'deck', state: 'current', compiledAt: '2026-12-01T00:00:00+00:00', checkedAt: null, rulesChange: null });
  vi.mocked(api.checkDeckPlaybook).mockResolvedValue({ deckId: 'deck', state: 'rules', compiledAt: null, checkedAt: '2026-12-05T00:00:00+00:00', rulesChange: { at: '2026-12-05T00:00:00+00:00', cards: ['Lotus Field'] } });
  render(<DeckPlaybookStatus deckId="deck" format="legacy" />);

  expect(await screen.findByText('Up to date.')).toBeInTheDocument();
  expect(api.checkDeckPlaybook).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Check rules' }));
  expect(await screen.findByText(/Rules changed on 2026-12-05: Lotus Field/)).toBeInTheDocument();
  expect(api.checkDeckPlaybook).toHaveBeenCalledWith('deck', 'legacy');
});
