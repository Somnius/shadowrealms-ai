import { render, screen, waitFor } from '@testing-library/react';
import setupUser from '../../../design/testing/setupUser';
import { DesignProvider, ToastProvider } from '../../../design';
import SttEnginePanel from '../SttEnginePanel';

const mockFetch = jest.fn();
jest.mock('../../../app/http', () => ({
  ...jest.requireActual('../../../app/http'),
  apiFetch: (...a) => mockFetch(...a),
  getCurrentToken: () => 'tok',
}));

const wrap = (ui) => render(<DesignProvider><ToastProvider>{ui}</ToastProvider></DesignProvider>);
const BASE = {
  engine: 'auto', threads: 4, beam: 4, retry_empty: true, tinyasr_flag: 0.9, engines: ['auto', 'tinyasr', 'whisper'],
  speech_up: true, whisper_installed: true, tinyasr: { binary: true, langs: ['el', 'en'], detector: true }, counts: { tinyasr: 3, whisper: 1, fallback: 1, failed: 0 },
  whisper_loaded: false, vram_free_mb: 900, vram_needed_mb: 2150,
};

beforeEach(() => mockFetch.mockReset());

test('shows the speech service state and saves the engine settings', async () => {
  mockFetch.mockImplementation(async (tok, path, opts) => ({ ok: true, data: { ...BASE, ...(opts && opts.body) } }));
  const user = setupUser();
  wrap(<SttEnginePanel />);
  expect((await screen.findByText(/tinyasr languages:/)).parentElement).toHaveTextContent('el, en');
  expect(screen.getByTestId('stt-counts')).toHaveTextContent('tinyasr 3, Whisper 1, fallbacks 1, failed 0, language corrected 0');
  expect(screen.getByText(/GPU memory free/).parentElement).toHaveTextContent('900 / 2150 MB');
  await user.selectOptions(screen.getByLabelText('tinyasr CPU threads'), '6');
  await user.selectOptions(screen.getByLabelText(/tinyasr beam/), '2');
  await user.click(screen.getByLabelText(/Ask Whisper again/));
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(mockFetch).toHaveBeenCalledWith('tok', '/voice/stt-settings', {
    method: 'PUT', body: { engine: 'auto', threads: 6, beam: 2, retry_empty: false, tinyasr_flag: 0.9 },
  }));
});

test('whisper only hides the tinyasr options; a missing tinyasr is reported', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, tinyasr: { binary: false, langs: [] } } });
  const user = setupUser();
  wrap(<SttEnginePanel />);
  expect(await screen.findByText(/tinyasr is not installed/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Engine'), 'tinyasr');
  expect(screen.getByText(/every recording will fail/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Engine'), 'whisper');
  expect(screen.queryByLabelText('tinyasr CPU threads')).not.toBeInTheDocument();
  expect(screen.queryByText(/tinyasr is not installed/)).not.toBeInTheDocument();
});

test('a speech service that is down is said so', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, speech_up: false, tinyasr: null, counts: null, vram_free_mb: null } });
  wrap(<SttEnginePanel />);
  expect(await screen.findByText(/speech service is not reachable/)).toBeInTheDocument();
});

test('without Whisper: its option is off, the retry is hidden and the way to add it is shown', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, whisper_installed: false } });
  wrap(<SttEnginePanel />);
  expect(await screen.findByText(/build\.sh --whisper/)).toBeInTheDocument();
  expect(screen.getByRole('option', { name: 'Whisper only (GPU)' })).toBeDisabled();
  expect(screen.queryByLabelText(/Ask Whisper again/)).not.toBeInTheDocument();
});

test('“Whisper only” saved but Whisper gone: a warning', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, engine: 'whisper', whisper_installed: false } });
  wrap(<SttEnginePanel />);
  expect(await screen.findByText(/every recording will fail/)).toBeInTheDocument();
});

test('neither engine installed: no claim that Whisper takes over', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: { ...BASE, whisper_installed: false, tinyasr: { binary: false, langs: [] } } });
  wrap(<SttEnginePanel />);
  expect(await screen.findByText(/Neither tinyasr nor Whisper/)).toBeInTheDocument();
  expect(screen.queryByText(/recordings use Whisper/)).not.toBeInTheDocument();
});
