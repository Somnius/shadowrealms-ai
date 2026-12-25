/**
 * A player with an active locked character in another chronicle is told at the start of the
 * character page, not by the server after the whole sheet (backend: single_locked_pc_conflict).
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { DesignProvider, ToastProvider } from '../../../design';
import CharacterCreatePage from '../CharacterCreatePage';
import { lockedChronicleIds } from '../lockedCharacter';

const mockApi = jest.fn();
const mockAuth = { token: 'x', user: { id: 13, username: 'volkan', role: 'player' }, refreshUser: () => {} };
jest.mock('../../../app/AuthContext', () => ({ useAuth: () => mockAuth, useApi: () => mockApi }));
const mockChronicles = {
  chronicles: [
    { id: 8, name: 'Athens by Night', game_system: 'vampire', rules_edition: 'v5' },
    { id: 9, name: 'Constantinople Nights', game_system: 'vampire', rules_edition: 'classic' },
    { id: 12, name: 'Wolves of Pindus', game_system: 'werewolf', rules_edition: 'classic' },
  ],
  reload: () => {},
};
jest.mock('../../../app/ChroniclesContext', () => ({ useChronicles: () => mockChronicles }));

const player = { id: 13, role: 'player', allow_multi_campaign_play: false };
const locked = { id: 1, user_id: 13, campaign_id: 8, is_active: true, sheet_locked: true, name: 'Volkan', system_type: 'vampire', rules_edition: 'v5' };
const NOTICE = /You already have a locked character in another chronicle/;
const ok = (data) => ({ ok: true, status: 200, data });
const fail = { ok: false, status: 0, data: {} };

let me;
let characters;
beforeEach(() => {
  global.fetch = jest.fn(async () => ({ ok: false, status: 404, json: async () => ({}) }));
  me = ok(player);
  characters = ok({ characters: [locked] });
  mockApi.mockImplementation(async (path) => (path === '/users/me' ? me : path === '/characters/' ? characters : fail));
});

async function open(query) {
  render(
    <DesignProvider>
      <ToastProvider>
        <MemoryRouter initialEntries={[`/characters/new${query}`]}>
          <CharacterCreatePage />
        </MemoryRouter>
      </ToastProvider>
    </DesignProvider>
  );
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}
const classicForge = () => screen.queryByRole('heading', { name: 'Character sheet forge' });

test('the rule is the same as the server’s', () => {
  expect(lockedChronicleIds(player, [locked])).toEqual([8]);
  expect(lockedChronicleIds({ ...player, role: 'helper' }, [locked])).toEqual([]);
  expect(lockedChronicleIds({ ...player, role: 'admin' }, [locked])).toEqual([]);
  expect(lockedChronicleIds({ ...player, allow_multi_campaign_play: true }, [locked])).toEqual([]);
  expect(lockedChronicleIds(null, [locked])).toEqual([]);
  // no chronicle yet (imported, a ghoul), inactive, open sheet, someone else's: none of them counts
  const others = [{ campaign_id: null }, { is_active: false }, { sheet_locked: false }, { user_id: 14 }];
  expect(lockedChronicleIds(player, others.map((o) => ({ ...locked, ...o })))).toEqual([]);
});

test('another chronicle: told at the start, no sheet to fill in; their own chronicle still opens the forge', async () => {
  await open('?chronicle=9');
  expect(screen.getByRole('alert')).toHaveTextContent(NOTICE);
  expect(classicForge()).toBeNull();
  fireEvent.change(screen.getByLabelText('Chronicle'), { target: { value: '12' } });
  expect(screen.getByRole('alert')).toHaveTextContent(NOTICE);
  fireEvent.change(screen.getByLabelText('Chronicle'), { target: { value: '8' } });
  expect(screen.queryByText(NOTICE)).toBeNull();
  expect(screen.getByRole('button', { name: 'Full forge' })).toBeVisible();
});

test('a V5 chronicle: the forge is hidden behind the notice', async () => {
  characters = ok({ characters: [{ ...locked, campaign_id: 9 }] });
  await open('?chronicle=8');
  expect(screen.getByRole('alert')).toHaveTextContent(NOTICE);
  expect(screen.queryByRole('button', { name: 'Full forge' })).toBeNull();
});

test('the character’s own chronicle opens as before', async () => {
  characters = ok({ characters: [{ ...locked, campaign_id: 9 }] });
  await open('?chronicle=9');
  expect(screen.queryByText(NOTICE)).toBeNull();
  expect(classicForge()).toBeInTheDocument();
});

test('allowed by an administrator, or staff: no notice', async () => {
  me = ok({ ...player, allow_multi_campaign_play: true });
  await open('?chronicle=9');
  expect(screen.queryByText(NOTICE)).toBeNull();
  expect(classicForge()).toBeInTheDocument();
  expect(mockApi).not.toHaveBeenCalledWith('/characters/');
});

test.each(['me', 'characters', 'throw'])('the check can’t be made (%s): the forge opens as before', async (what) => {
  if (what === 'me') me = fail;
  if (what === 'characters') characters = fail;
  if (what === 'throw') mockApi.mockImplementation(async () => { throw new Error('gone'); });
  await open('?chronicle=9');
  expect(screen.queryByText(NOTICE)).toBeNull();
  expect(classicForge()).toBeInTheDocument();
});

test('a ghoul has no chronicle: never checked', async () => {
  await open('?ghoul_of=1');
  expect(screen.queryByText(NOTICE)).toBeNull();
  expect(mockApi).not.toHaveBeenCalledWith('/users/me');
});
