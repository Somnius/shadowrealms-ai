import { render, screen } from '@testing-library/react';
import setupUser from '../../design/testing/setupUser';
import { DesignProvider } from '../../design';
import { version } from '../../../package.json';
import Footer from '../Footer';

test('the version badge is reached with Tab and opens the README with Enter', async () => {
  global.fetch = jest.fn(async () => ({ ok: true, text: async () => '# Hello realm' }));
  const user = setupUser();
  render(
    <DesignProvider>
      <Footer />
    </DesignProvider>
  );
  await user.tab();
  const badge = screen.getByRole('button', { name: `v${version}` });
  expect(badge).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(await screen.findByRole('dialog')).toBeInTheDocument();
  expect(await screen.findByText('Hello realm')).toBeInTheDocument();
});

test('hovering the badge leaves no inline shadow behind (it would hide the focus ring)', async () => {
  const user = setupUser();
  render(<Footer />);
  const badge = screen.getByRole('button', { name: `v${version}` });
  await user.hover(badge);
  expect(badge.style.boxShadow).not.toBe('');
  await user.unhover(badge);
  expect(badge.style.boxShadow).toBe('');
});
