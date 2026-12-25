/** The forges' sticky bar must be opaque: the sheet scrolls behind it. */
import { render } from '@testing-library/react';
import CharacterCreationWizard from '../CharacterCreationWizard';
import V5CharacterCreationWizard from '../characterCreation/V5CharacterCreationWizard';
import GhoulForge from '../characterCreation/ghoul/GhoulForge';
import ClassicGhoulForge from '../characterCreation/classicGhoul/ClassicGhoulForge';
import { DARIUS } from '../../characterSheet/v5/__fixtures__/ghoulFixtures';

const THEO = { id: 21, name: 'Theo', user_id: 3, rules_edition: 'classic', system_type: 'vampire', wod_meta: { clan: 'Ventrue', disciplines: [] } };
const chronicle = (rules_edition) => [{ id: 2, name: 'Blood', game_system: 'vampire', rules_edition }];

beforeEach(() => {
  global.fetch = jest.fn(async () => ({ ok: false, status: 404, json: async () => ({}) }));
});

test.each([
  ['Classic', () => <CharacterCreationWizard token="x" campaigns={chronicle('classic')} />],
  ['V5', () => <V5CharacterCreationWizard token="x" campaigns={chronicle('v5')} campaignId="2" onCampaignChange={() => {}} />],
  ['V5 ghoul', () => <GhoulForge token="x" characters={[DARIUS]} chronicles={[]} domitorId={DARIUS.id} />],
  ['Classic ghoul', () => <ClassicGhoulForge token="x" characters={[THEO]} domitorId="21" />],
])('%s forge', (_name, forge) => {
  const { container } = render(forge());
  const bars = [...container.querySelectorAll('div')].filter((el) => el.style.position === 'sticky');
  expect(bars).toHaveLength(1);
  expect(bars[0].style.background).toBe('rgb(15, 23, 41)');
});
