import { render, screen, waitFor } from '@testing-library/react';
import setupUser from '../../../design/testing/setupUser';
import { DesignProvider, ToastProvider } from '../../../design';
import ModelIdlePanel from '../ModelIdlePanel';

const mockFetch = jest.fn();
jest.mock('../../../app/http', () => ({
  ...jest.requireActual('../../../app/http'),
  apiFetch: (...a) => mockFetch(...a),
  getCurrentToken: () => 'tok',
}));

const wrap = () => render(<DesignProvider><ToastProvider><ModelIdlePanel /></ToastProvider></DesignProvider>);
const BASE = { minutes: null, gate: true, available: true, models: [{ id: 'strata-qwen4', ttl_minutes: 5, idle_s: 130 }] };
const PATH = '/admin/local-model-idle';
const LABEL = /Unload the model when/;

beforeEach(() => mockFetch.mockReset());

test('shows the loaded model, saves a time and goes back to llama-swap’s own', async () => {
  mockFetch.mockImplementation(async (tok, path, opts) => ({ ok: true, data: { ...BASE, ...(opts && opts.body) } }));
  const user = setupUser();
  wrap();
  expect(await screen.findByLabelText(LABEL)).toHaveValue('');
  expect(screen.getByTestId('model-idle-loaded')).toHaveTextContent('strata-qwen4 (last used 2 min ago, llama-swap’s own time 5 min)');
  await user.selectOptions(screen.getByLabelText(LABEL), '30');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(mockFetch).toHaveBeenCalledWith('tok', PATH, { method: 'PUT', body: { minutes: 30 } }));
  await user.selectOptions(screen.getByLabelText(LABEL), '');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(mockFetch).toHaveBeenCalledWith('tok', PATH, { method: 'PUT', body: { minutes: null } }));
});

test('a saved time that is not in the list is still shown', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, minutes: 7, models: [] } });
  wrap();
  expect(await screen.findByLabelText(LABEL)).toHaveValue('7');
  expect(screen.getByTestId('model-idle-loaded')).toHaveTextContent('none');
});

test('without the local gate there is only an explanation', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, gate: false, available: false, models: [] } });
  wrap();
  expect(await screen.findByText(/LOCAL_GATE_SESSION/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
});

test('a gate that is down and a failed load are said so', async () => {
  mockFetch.mockResolvedValueOnce({ ok: true, data: { ...BASE, available: false, models: [] } });
  const { unmount } = wrap();
  expect(await screen.findByText(/has no effect right now/)).toBeInTheDocument();
  unmount();
  mockFetch.mockResolvedValueOnce({ ok: false, data: {} });
  wrap();
  expect(await screen.findByText(/Could not read this setting/)).toBeInTheDocument();
});
