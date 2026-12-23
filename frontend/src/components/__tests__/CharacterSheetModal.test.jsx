import { render, screen } from '@testing-library/react';
import CharacterSheetModal from '../CharacterSheetModal';

jest.mock('../FallenNote', () => function FallenNote({ character }) {
  return character.fallen;
});

const show = (character) => render(<CharacterSheetModal character={{ id: 1, name: 'Ada', system_type: 'vampire', ...character }} onClose={() => {}} />);

test('a Classic sheet lists the custom Abilities in their column', () => {
  show({
    wod_meta: {},
    skills: { talents: { brawl: 2 }, custom: { talents: [{ label: 'Carousing', dots: 3 }, null, { label: '', dots: 1 }], skills: 'x' } },
  });
  expect(screen.getByText('Carousing')).toBeInTheDocument();
});

test('malformed rows are skipped, the rest of the Classic sheet shows', () => {
  show({
    wod_meta: { clan: { a: 1 }, disciplines: [null, 'x', { name: 'Dominate', dots: 2 }], backgrounds: [null, { name: { a: 1 }, dots: 1 }] },
    merits_flaws: { entries: [null, { name: 'Night Sight', points: 1 }], notes: { a: 1 } },
  });
  expect(screen.getByText(/Dominate/)).toBeInTheDocument();
  expect(screen.getByText('Night Sight')).toBeInTheDocument();
  expect(screen.queryByTestId('sheet-broken')).toBeNull();
});

test('a V5 sheet with a null touchstone still shows', () => {
  show({ rules_edition: 'v5', wod_meta: { edition: 'v5', clan: 'Tremere', touchstones: [null, { name: 'Eva', conviction: 'Never harm a child' }] } });
  expect(screen.getByText('Never harm a child')).toBeInTheDocument();
});

test('a shape the sheet cannot draw shows a note instead of taking the page down', () => {
  const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
  show({ fallen: { a: 1 }, wod_meta: {} });
  expect(screen.getByTestId('sheet-broken')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
  spy.mockRestore();
});
