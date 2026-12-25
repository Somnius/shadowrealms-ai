/**
 * The "Your V5 roll" panel shows the result, so it waits for the roll's animation: it appears when
 * the dice land, when the player closes the animation, and at once when there is no animation.
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { DesignProvider, ToastProvider } from '../../../design';
import PlayPage from '../PlayPage';

const mockCampaign = { id: 3, name: 'Athens', game_system: 'vampire', rules_edition: 'v5' };
const mockApi = async (path) => {
  if (path === '/campaigns/3') return { ok: true, status: 200, data: mockCampaign };
  if (path === '/campaigns/3/locations') return { ok: true, status: 200, data: [{ id: 7, name: 'Agora', type: 'ic', is_active: true }] };
  return { ok: false, status: 404, data: {} };
};
const mockAuth = { user: { id: 13, username: 'volkan', role: 'player' }, isAdmin: false };
jest.mock('../../../app/AuthContext', () => ({ useAuth: () => mockAuth, useApi: () => mockApi }));
const mockChronicles = { chronicles: [], byId: () => null, reload: () => {} };
jest.mock('../../../app/ChroniclesContext', () => ({ useChronicles: () => mockChronicles }));
jest.mock('../../../app/SheetContext', () => ({ useSheet: () => ({ openSheet: () => {} }) }));
jest.mock('../../../app/ChronicleRail', () => () => null);
jest.mock('../../chat/useLiveUpdates', () => ({ useLiveUpdates: () => 'live' }));
let mockMessages;
jest.mock('../../chat/useRoomMessages', () => ({
  ...jest.requireActual('../../chat/useRoomMessages'),
  useRoomMessages: () => ({ messages: mockMessages, status: 'ready', markRead: async () => false, fetchSince: () => {}, refresh: () => {} }),
}));
let mockRoll;
jest.mock('../../dice/useDiceActions', () => ({
  useDiceActions: () => ({ lastV5Roll: mockRoll, setLastV5Roll: () => {}, reroll: () => {}, roll: () => {}, rouse: () => {} }),
}));

const marker = (id, startedAtMs) => ({
  id: 10,
  location_id: 7,
  ai_message_kind: `dice_animation:${id}`,
  content: JSON.stringify({ animation_id: id, started_at_ms: startedAtMs, duration_ms: 3000, rules_edition: 'v5', difficulty: 2, dice_preview: [8, 6, 3], hunger_flags: [false, false, true], successes: 2, outcome: 'win' }),
});

beforeEach(() => {
  jest.useFakeTimers();
  mockMessages = [marker('a1', Date.now())];
  mockRoll = { roll_id: 5, animationId: 'a1', rules_edition: 'v5', normal_dice: [8, 6], hunger_dice: [3], difficulty: 2, successes: 2, outcome: 'win', campaignId: 3, locationId: 7 };
});
afterEach(() => jest.useRealTimers());

async function open() {
  render(
    <DesignProvider>
      <ToastProvider>
        <MemoryRouter initialEntries={['/c/3/7']}>
          <Routes>
            <Route path="/c/:id/:locationId" element={<PlayPage />} />
          </Routes>
        </MemoryRouter>
      </ToastProvider>
    </DesignProvider>
  );
  await act(async () => {
    await jest.advanceTimersByTimeAsync(10);
  });
}
const panel = () => screen.queryByTestId('v5-reroll-panel');

test('hidden while the dice roll, shown once they land', async () => {
  await open();
  expect(screen.getByText('Rolling…')).toBeInTheDocument();
  expect(panel()).toBeNull();
  await act(async () => {
    await jest.advanceTimersByTimeAsync(3000);
  });
  expect(panel()).not.toBeNull();
});

test('closing the animation shows the panel at once', async () => {
  await open();
  expect(panel()).toBeNull();
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(screen.queryByText('Rolling…')).toBeNull();
  expect(panel()).not.toBeNull();
});

test('no animation for the roll (missed, or another room): the panel is there', async () => {
  mockMessages = [marker('a1', Date.now() - 20000)];
  await open();
  expect(screen.queryByText('Rolling…')).toBeNull();
  expect(panel()).not.toBeNull();
});

test("another player's roll does not take the panel away", async () => {
  mockMessages = [marker('b2', Date.now())];
  await open();
  expect(screen.getByText('Rolling…')).toBeInTheDocument();
  expect(panel()).not.toBeNull();
});
