import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { ToastProvider } from '../../design';
import AdminPage from '../AdminPage';

const ui = (path, token) => (
  <ToastProvider>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/admin/*" element={<AdminPage token={token} user={{ id: 1, username: 'boss', role: 'admin' }} />} />
      </Routes>
    </MemoryRouter>
  </ToastProvider>
);

async function flush() {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

/** routes: [url part, status, body or () => body]; everything else answers []. */
function serve(routes) {
  global.fetch = jest.fn(async (url, opts = {}) => {
    const hit = routes.find(([part, , , method]) => String(url).includes(part) && (!method || method === (opts.method || 'GET')));
    const status = hit ? hit[1] : 200;
    const body = hit ? (typeof hit[2] === 'function' ? hit[2]() : hit[2]) : [];
    const res = { ok: status < 400, status, headers: { get: () => null }, json: async () => body };
    res.clone = () => res;
    return res;
  });
}
const calls = (part) => global.fetch.mock.calls.filter(([url]) => String(url).includes(part));

afterEach(() => jest.restoreAllMocks());

test('a renewed token keeps the unsaved master prompt; an untouched one follows the server', async () => {
  let saved = 'saved prompt';
  serve([['/admin/ai-settings', 200, () => ({ lm_studio_model: '', ai_master_system_prompt: saved })]]);
  const view = render(ui('/admin/ai', 'one'));
  await flush();
  const box = () => screen.getByLabelText('Master system prompt (global)');
  expect(box()).toHaveValue('saved prompt');
  saved = 'changed elsewhere';
  view.rerender(ui('/admin/ai', 'two'));
  await flush();
  expect(box()).toHaveValue('changed elsewhere');
  fireEvent.change(box(), { target: { value: 'my draft' } });
  view.rerender(ui('/admin/ai', 'three'));
  await flush();
  expect(box()).toHaveValue('my draft');
});

test('Cancel in the downtime prompts sends nothing', async () => {
  serve([['/admin/downtime-requests', 200, { requests: [{ id: 4, status: 'pending', username: 'alice', character_name: 'Anna' }] }]]);
  jest.spyOn(window, 'prompt').mockReturnValue(null);
  render(ui('/admin/downtime', 'one'));
  await flush();
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
  await flush();
  expect(window.prompt).toHaveBeenCalledTimes(2);
  expect(calls('/downtime-requests/4')).toHaveLength(0);
  expect(screen.queryByText('Reason is required to reject.')).toBeNull();
});

test('a switched-off account shows as disabled with Unban, and a failed unban says why', async () => {
  serve([
    ['/unban', 500, { error: 'nope' }],
    ['/admin/users', 200, [
      { id: 3, username: 'alice', email: 'a@x', role: 'player', is_active: false, is_banned: false },
      { id: 9, username: 'ic_history_archive', email: 'z@x', role: 'player', is_active: false, is_banned: false },
    ]],
  ]);
  render(ui('/admin/users', 'one'));
  await flush();
  expect(screen.getAllByText('Disabled')).toHaveLength(2);
  expect(screen.queryByRole('button', { name: 'Ban' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Unban' })); // one only: not for the archive account
  fireEvent.click(await screen.findByRole('button', { name: 'Yes, unban' }));
  await waitFor(() => expect(screen.getByText('nope')).toBeInTheDocument());
});
