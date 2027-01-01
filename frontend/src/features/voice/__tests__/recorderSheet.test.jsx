import { act, render, screen, waitFor } from '@testing-library/react';
import setupUser from '../../../design/testing/setupUser';
import { DesignProvider } from '../../../design';
import Composer, { voiceOptions } from '../../chat/Composer';
import { sttErrorText } from '../RecorderSheet';

jest.mock('../../../app/http', () => ({
  API_URL: '/api',
  authFetch: (...a) => mockAuthFetch(...a),
  getCurrentToken: () => 'tok',
  apiFetch: jest.fn(),
  errorText: (d, f) => f,
}));
const mockAuthFetch = jest.fn();
// The composer's slash list request is not part of the voice flow (the fallback list is used here).
jest.mock('../../chat/slashCommands', () => ({
  ...jest.requireActual('../../chat/slashCommands'),
  useSlashCommands: () => null,
}));

class FakeRecorder {
  static isTypeSupported(m) {
    return m === 'audio/mp4';
  }
  constructor(stream, opts) {
    this.state = 'inactive';
    this.mimeType = opts.mimeType;
    FakeRecorder.last = this;
  }
  start() {
    this.state = 'recording';
  }
  stop() {
    this.state = 'inactive';
    this.ondataavailable({ data: new Blob(['x'], { type: 'audio/mp4' }) });
    this.onstop();
  }
}

const getUserMedia = jest.fn();
beforeEach(() => {
  sessionStorage.clear();
  global.MediaRecorder = FakeRecorder;
  global.URL.createObjectURL = jest.fn(() => 'blob:1');
  global.URL.revokeObjectURL = jest.fn();
  Object.defineProperty(global.navigator, 'mediaDevices', { value: { getUserMedia }, configurable: true });
  getUserMedia.mockReset();
  mockAuthFetch.mockReset();
});
afterEach(() => {
  delete global.MediaRecorder;
});

const userRow = { id: 1, username: 'lef' };
const character = { id: 7, name: 'Yorika' };

function renderIt(voice) {
  return render(
    <DesignProvider>
      <Composer
        roomName="Elysium"
        speakAs="character"
        voices={voiceOptions({ character, user: userRow, canStaff: false })}
        onSpeakAsChange={jest.fn()}
        character={character}
        onSend={jest.fn()}
        draftKey="r1"
        voice={voice}
      />
    </DesignProvider>
  );
}

test('record → review → transcribe → edit → send with the clip; the box comes back after', async () => {
  const u = setupUser();
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: jest.fn() }] });
  mockAuthFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ clip_id: 'c'.repeat(32), job_id: 'j1', state: 'queued' }) });
  const api = jest.fn().mockResolvedValue({ ok: true, data: { state: 'done', text: 'Um, I open the door.', clip_id: 'c'.repeat(32) } });
  const onSend = jest.fn().mockResolvedValue(true);
  renderIt({ api, campaignId: 1, locationId: 2, lang: 'en', maxSeconds: 180, phoneDictation: false, canPhoneDictate: false, onSend });
  await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
  expect(screen.getByTestId('recorder-sheet')).toBeInTheDocument();
  await waitFor(() => expect(FakeRecorder.last && FakeRecorder.last.state).toBe('recording'));
  expect(mockAuthFetch).not.toHaveBeenCalled(); // nothing goes up while recording
  await u.click(screen.getByRole('button', { name: 'Stop' }));
  expect(screen.getByRole('slider', { name: 'Position in the recording' })).toBeInTheDocument();
  const rate = screen.getByTestId('rate');
  expect(rate).toHaveTextContent('1×');
  await u.click(rate);
  expect(rate).toHaveTextContent('1.25×');
  expect(mockAuthFetch).not.toHaveBeenCalled(); // nor while reviewing
  await u.click(screen.getByTestId('spoken-el')); // speaking Greek: the transcriber is told so
  expect(screen.getByTestId('spoken-el')).toHaveAttribute('aria-pressed', 'true');
  await act(async () => {
    await u.click(screen.getByRole('button', { name: 'Transcribe' }));
  });
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'What you said' })).toHaveValue('I open the door.'), { timeout: 3000 });
  expect(mockAuthFetch.mock.calls[0][0]).toBe('/api/voice/clips');
  expect(mockAuthFetch.mock.calls[0][1].body.get('lang')).toBe('el');
  await u.click(screen.getByRole('button', { name: 'Send' }));
  expect(onSend).toHaveBeenCalledWith({ text: 'I open the door.', clipId: 'c'.repeat(32), source: 'voice' });
  await waitFor(() => expect(screen.queryByTestId('recorder-sheet')).toBeNull());
});

test('the other language was spoken: said so, translated to the write-in language, the saved button kept', async () => {
  const u = setupUser();
  localStorage.setItem('sr.voice.spokenLang', 'en');
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: jest.fn() }] });
  mockAuthFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ clip_id: 'c'.repeat(32), job_id: 'j1', state: 'queued' }) });
  const api = jest.fn().mockResolvedValue({ ok: true, data: { state: 'done', text: 'Ανοίγω την πόρτα.', lang: 'el', lang_switched: true, translated: { lang: 'en', text: 'I open the door.' } } });
  const onSend = jest.fn().mockResolvedValue(true);
  renderIt({ api, campaignId: 1, locationId: 2, lang: 'en', writeLang: 'en', maxSeconds: 180, onSend });
  await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
  await waitFor(() => expect(FakeRecorder.last && FakeRecorder.last.state).toBe('recording'));
  await u.click(screen.getByRole('button', { name: 'Stop' }));
  await act(async () => {
    await u.click(screen.getByRole('button', { name: 'Transcribe' }));
  });
  expect(await screen.findByTestId('heard-other', {}, { timeout: 3000 })).toHaveTextContent('You spoke Greek');
  await u.click(screen.getByRole('button', { name: 'Send' }));
  expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: 'I open the door.', original: { text: 'Ανοίγω την πόρτα.', lang: 'el' } }));
  expect(localStorage.getItem('sr.voice.spokenLang')).toBe('en');
  localStorage.removeItem('sr.voice.spokenLang');
});

test('microphone denied: the record button becomes mic-off with the Settings hint', async () => {
  const u = setupUser();
  getUserMedia.mockRejectedValue(Object.assign(new Error('no'), { name: 'NotAllowedError' }));
  renderIt({ api: jest.fn(), campaignId: 1, locationId: 2, lang: 'en', maxSeconds: 180, onSend: jest.fn() });
  await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
  const off = await screen.findByTestId('mic-off');
  expect(screen.queryByTestId('mic')).toBeNull();
  await u.click(off);
  expect(screen.getByText(/Allow the microphone for this site/)).toBeInTheDocument();
});

test('no recorder and no dictation: no mic button at all', () => {
  delete global.MediaRecorder;
  renderIt({ api: jest.fn(), campaignId: 1, locationId: 2, lang: 'en', onSend: jest.fn() });
  expect(screen.queryByTestId('mic')).toBeNull();
});

test('write in the other language: both texts shown, the translation sent with the original', async () => {
  const u = setupUser();
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: jest.fn() }] });
  mockAuthFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ clip_id: 'c'.repeat(32), job_id: 'j1', state: 'queued' }) });
  const api = jest.fn().mockResolvedValue({
    ok: true,
    data: { state: 'done', text: 'Ανοίγω την πόρτα.', clip_id: 'c'.repeat(32), translated: { lang: 'en', text: 'I open the door.' } },
  });
  const onSend = jest.fn().mockResolvedValue(true);
  renderIt({ api, campaignId: 1, locationId: 2, lang: 'el', writeLang: 'en', maxSeconds: 180, onSend });
  await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
  await waitFor(() => expect(FakeRecorder.last && FakeRecorder.last.state).toBe('recording'));
  await u.click(screen.getByRole('button', { name: 'Stop' }));
  await act(async () => {
    await u.click(screen.getByRole('button', { name: 'Transcribe' }));
  });
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'English (sent)' })).toHaveValue('I open the door.'), { timeout: 3000 });
  expect(screen.getByRole('textbox', { name: 'What you said' })).toHaveValue('Ανοίγω την πόρτα.');
  await u.click(screen.getByRole('button', { name: 'Send' }));
  expect(onSend).toHaveBeenCalledWith({
    text: 'I open the door.', clipId: 'c'.repeat(32), source: 'voice', original: { text: 'Ανοίγω την πόρτα.', lang: 'el' },
  });
});

test('the mic tap asks for the microphone itself (iOS), once; backgrounding stops and goes to review', async () => {
  const u = setupUser();
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: jest.fn() }] });
  renderIt({ api: jest.fn(), campaignId: 1, locationId: 2, lang: 'en', maxSeconds: 180, onSend: jest.fn() });
  await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
  expect(getUserMedia).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(FakeRecorder.last && FakeRecorder.last.state).toBe('recording'));
  expect(getUserMedia).toHaveBeenCalledTimes(1);
  Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  delete document.visibilityState;
  expect(screen.getByRole('slider', { name: 'Position in the recording' })).toBeInTheDocument();
});

test('phone dictation unavailable and the line typed: sent as a normal line, not as voice', async () => {
  const u = setupUser();
  const onSend = jest.fn().mockResolvedValue(true);
  renderIt({ api: jest.fn(), campaignId: 1, locationId: 2, lang: 'en', maxSeconds: 180, phoneDictation: true, canPhoneDictate: true, onSend });
  await u.click(screen.getByRole('button', { name: 'Dictate a message' }));
  expect(getUserMedia).not.toHaveBeenCalled();
  const box = await screen.findByRole('textbox', { name: 'What you said' });
  await u.type(box, 'I open the door');
  await u.click(screen.getByRole('button', { name: 'Send' }));
  expect(onSend).toHaveBeenCalledWith({ text: 'I open the door', clipId: null, source: null });
});

test('phone dictation started after a failed transcription stops when the sheet is closed', async () => {
  const u = setupUser();
  const started = [];
  class FakeRecognition {
    constructor() {
      this.stop = jest.fn(() => this.onend && this.onend());
      started.push(this);
    }
    start() {}
  }
  window.SpeechRecognition = FakeRecognition;
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: jest.fn() }] });
  mockAuthFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ clip_id: 'c'.repeat(32), job_id: 'j1', state: 'queued' }) });
  const api = jest.fn().mockResolvedValue({ ok: true, data: { state: 'failed', error: 'speech_unavailable' } });
  const view = renderIt({ api, campaignId: 1, locationId: 2, lang: 'en', maxSeconds: 180, phoneDictation: false, canPhoneDictate: true, onSend: jest.fn() });
  try {
    await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
    await waitFor(() => expect(FakeRecorder.last && FakeRecorder.last.state).toBe('recording'));
    await u.click(screen.getByRole('button', { name: 'Stop' }));
    await act(async () => {
      await u.click(screen.getByRole('button', { name: 'Transcribe' }));
    });
    await u.click(await screen.findByRole('button', { name: /Use phone dictation/ }, { timeout: 3000 }));
    expect(started).toHaveLength(1);
    expect(started[0].stop).not.toHaveBeenCalled();
    view.unmount();
    expect(started[0].stop).toHaveBeenCalledTimes(1);
  } finally {
    delete window.SpeechRecognition;
  }
});

test('the "you spoke" note goes away when the language is picked by hand', async () => {
  const u = setupUser();
  localStorage.setItem('sr.voice.spokenLang', 'en');
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: jest.fn() }] });
  mockAuthFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ clip_id: 'c'.repeat(32), job_id: 'j1', state: 'queued' }) });
  const api = jest.fn().mockResolvedValue({ ok: true, data: { state: 'done', text: 'Ανοίγω την πόρτα.', lang: 'el', lang_switched: true } });
  renderIt({ api, campaignId: 1, locationId: 2, lang: 'en', writeLang: 'same', maxSeconds: 180, onSend: jest.fn() });
  await u.click(screen.getByRole('button', { name: 'Record a voice message' }));
  await waitFor(() => expect(FakeRecorder.last && FakeRecorder.last.state).toBe('recording'));
  await u.click(screen.getByRole('button', { name: 'Stop' }));
  await act(async () => {
    await u.click(screen.getByRole('button', { name: 'Transcribe' }));
  });
  expect(await screen.findByTestId('heard-other', {}, { timeout: 3000 })).toBeInTheDocument();
  await u.click(screen.getByRole('button', { name: 'Back' }));
  await u.click(screen.getByTestId('spoken-en'));
  await act(async () => {
    await u.click(screen.getByRole('button', { name: 'Transcribe' }));
  });
  expect(screen.getByRole('button', { name: 'Send' })).toBeInTheDocument(); // the text step again
  expect(screen.queryByTestId('heard-other')).toBeNull();
  localStorage.removeItem('sr.voice.spokenLang');
});

test('a server with no transcriber says so', () => {
  ['stt_missing', 'whisper_missing', 'tinyasr_missing'].forEach((c) => expect(sttErrorText(c)).toMatch(/can’t write down recordings/));
});
