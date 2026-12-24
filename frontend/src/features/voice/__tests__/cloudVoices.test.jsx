import { render, screen, waitFor } from '@testing-library/react';
import setupUser from '../../../design/testing/setupUser';
import { DesignProvider, ToastProvider } from '../../../design';
import CloudVoicesPanel from '../CloudVoicesPanel';
import VoiceHealthPanel from '../VoiceHealthPanel';
import { ChronicleVoicePanel } from '../VoiceSettings';
import GeminiKeyPanel from '../GeminiKeyPanel';

const mockFetch = jest.fn();
jest.mock('../../../app/http', () => ({
  ...jest.requireActual('../../../app/http'),
  apiFetch: (...a) => mockFetch(...a),
  getCurrentToken: () => 'tok',
}));
const mockApi = jest.fn();
jest.mock('../../../app/AuthContext', () => ({ useApi: () => mockApi }));

const wrap = (ui) => render(<DesignProvider><ToastProvider>{ui}</ToastProvider></DesignProvider>);
const MODELS = ['gemini-3.8-flash-lite-tts', 'gemini-3.8-flash-tts'];

beforeEach(() => {
  mockFetch.mockReset();
  mockApi.mockReset();
});

test('admin panel shows keys present and saves the tier and model', async () => {
  mockFetch.mockImplementation(async (tok, path, opts) => ({
    ok: true,
    data: { tier: 'off', model: MODELS[0], models: MODELS, keys: { free: true, paid: false }, ...(opts && opts.body) },
  }));
  const user = setupUser();
  wrap(<CloudVoicesPanel />);
  expect((await screen.findByText(/Free key \(GEMINI_API_KEY\) set:/)).parentElement).toHaveTextContent('Yes');
  expect(screen.getByText(/Paid key/).parentElement).toHaveTextContent('No');
  expect(screen.getByText(/Google may use the text/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Cloud voices'), 'paid');
  expect(screen.getByText(/no key for this tier/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Model'), MODELS[1]);
  const over = screen.getByLabelText(/Use the site’s key for everyone/);
  expect(over).not.toBeChecked();
  await user.click(over);
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(mockFetch).toHaveBeenCalledWith('tok', '/voice/cloud-settings', { method: 'PUT', body: { tier: 'paid', model: MODELS[1], override: true } })
  );
});

test('health panel shows the cloud errors today and the last one', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: {
    speech: { up: true }, queues: {}, vram: {}, disk: {}, minutes_today: [],
    cloud: { tier: 'free', errors_today: 2, last_error: { code: 'rate_limited', at: '2026-10-17T10:00:00Z' } },
  } });
  wrap(<VoiceHealthPanel />);
  const line = await screen.findByTestId('cloud-health');
  expect(line).toHaveTextContent('Free tier');
  expect(line).toHaveTextContent('errors today: 2');
  expect(line).toHaveTextContent('Google’s rate limit (429)');
  expect(line).not.toHaveTextContent('rate_limited');
});

const CATALOG = {
  available: true,
  voices: [{ id: 'el-spyros', lang: 'el', accent: 'gr', gender: 'male', default_for: ['narrator'] }],
  cloud_voices: [{ id: 'gemini-Kore', engine: 'gemini', lang: 'multi', style: 'Firm', gender: 'female' }],
};

test('chronicle opt-in shows Gemini narrator voices and saves site_cloud_voices', async () => {
  const settings = { defaults: { storyteller: true, ic: true, ooc: true, dice: true }, site_cloud_voices: false };
  mockApi.mockImplementation(async (path) =>
    path === '/voice/voices'
      ? { ok: true, status: 200, data: CATALOG }
      : { ok: true, status: 200, data: { settings, can_edit: true, effective: {}, cloud_available: true, can_enable_cloud: true } });
  const user = setupUser();
  wrap(<ChronicleVoicePanel campaignId={4} />);
  const box = await screen.findByLabelText('Use cloud voices (Google Gemini)');
  const greek = await screen.findByLabelText('Greek');
  expect(greek).not.toHaveTextContent('Kore');
  await user.click(box);
  expect(screen.getByLabelText('Greek')).toHaveTextContent('Kore · Firm (Gemini)');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => {
    const put = mockApi.mock.calls.find((c) => c[1] && c[1].method === 'PUT');
    expect(put[1].body.site_cloud_voices).toBe(true);
  });
});

test('no cloud choice when the admin left cloud voices off', async () => {
  const settings = { defaults: { storyteller: true, ic: true, ooc: true, dice: true } };
  mockApi.mockImplementation(async (path) =>
    path === '/voice/voices'
      ? { ok: true, status: 200, data: { ...CATALOG, cloud_voices: [] } }
      : { ok: true, status: 200, data: { settings, can_edit: true, effective: {}, cloud_available: false } });
  wrap(<ChronicleVoicePanel campaignId={4} />);
  await screen.findByLabelText('Greek');
  expect(screen.queryByTestId('cloud-voices-choice')).toBeNull();
});

const storyteller = (on) => {
  const settings = { defaults: { storyteller: true, ic: true, ooc: true, dice: true }, site_cloud_voices: on };
  mockApi.mockImplementation(async (path) =>
    path === '/voice/voices'
      ? { ok: true, status: 200, data: CATALOG }
      : { ok: true, status: 200, data: { settings, can_edit: true, effective: {}, cloud_available: true, can_enable_cloud: false } });
};
const putBody = () => mockApi.mock.calls.filter((c) => c[1] && c[1].method === 'PUT').pop()[1].body;

test('a Storyteller cannot switch the site’s cloud voices on', async () => {
  storyteller(false);
  const user = setupUser();
  wrap(<ChronicleVoicePanel campaignId={4} />);
  expect(await screen.findByLabelText('Use cloud voices (Google Gemini)')).toBeDisabled();
  expect(screen.getByText(/Only a site admin can turn this on/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(putBody()).not.toHaveProperty('site_cloud_voices'));
});

test('a Storyteller can switch them off, and then not on again', async () => {
  storyteller(true);
  const user = setupUser();
  wrap(<ChronicleVoicePanel campaignId={4} />);
  const box = await screen.findByLabelText('Use cloud voices (Google Gemini)');
  await user.click(screen.getByRole('button', { name: 'Save' })); // untouched: nothing about cloud is sent
  await waitFor(() => expect(putBody()).not.toHaveProperty('site_cloud_voices'));
  await user.click(box);
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(putBody().site_cloud_voices).toBe(false));
  await waitFor(() => expect(box).toBeDisabled());
});

describe('own Gemini key', () => {
  const KEY = 'AIzaSyTESTtestTESTtestTESTtest_-12345';
  const answer = (put) => mockApi.mockImplementation(async (path, opts) => {
    if (opts && opts.method === 'PUT') return put;
    return { ok: true, status: 200, data: { set: false, masked: '' } };
  });

  test('saves the key, clears the field and shows only its tail', async () => {
    answer({ ok: true, status: 200, data: { set: true, masked: '••••2345', checked: true } });
    const user = setupUser();
    wrap(<GeminiKeyPanel />);
    const input = await screen.findByLabelText('Gemini API key');
    expect(input).toHaveAttribute('type', 'password');
    expect(screen.getByRole('button', { name: 'Save key' })).toBeDisabled();
    await user.type(input, KEY);
    await user.click(screen.getByRole('button', { name: 'Save key' }));
    expect(await screen.findByText('Key saved: ••••2345')).toBeInTheDocument();
    expect(mockApi).toHaveBeenCalledWith('/voice/gemini-key', { method: 'PUT', body: { key: KEY } });
    expect(screen.getByLabelText('New key')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Remove key' })).toBeEnabled();
  });

  test('a key Google refuses stays in the field and is not shown as saved', async () => {
    answer({ ok: false, status: 400, data: { error: 'x', code: 'GEMINI_KEY_REFUSED' } });
    const user = setupUser();
    wrap(<GeminiKeyPanel />);
    await user.type(await screen.findByLabelText('Gemini API key'), KEY);
    await user.click(screen.getByRole('button', { name: 'Save key' }));
    expect(await screen.findByText(/Google did not accept this key/)).toBeInTheDocument();
    expect(screen.getByText('No key saved.')).toBeInTheDocument();
    expect(screen.getByLabelText('Gemini API key')).toHaveValue(KEY);
  });
});

test('a Gemini narrator pick left from before stays visible and can be cleared', async () => {
  const settings = { defaults: { storyteller: true, ic: true, ooc: true, dice: true }, site_cloud_voices: false, narrator_voice_el: 'gemini-Puck' };
  mockApi.mockImplementation(async (path) =>
    path === '/voice/voices'
      ? { ok: true, status: 200, data: { ...CATALOG, cloud_voices: [] } }
      : { ok: true, status: 200, data: { settings, can_edit: true, effective: {}, cloud_available: false } });
  const user = setupUser();
  wrap(<ChronicleVoicePanel campaignId={4} />);
  const greek = await screen.findByLabelText('Greek');
  expect(greek).toHaveValue('gemini-Puck');
  await user.selectOptions(greek, '');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(putBody().narrator_voice_el).toBeNull());
});
