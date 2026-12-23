import * as clipPlayer from '../clipPlayer';

const mockFetches = [];
jest.mock('../../../app/http', () => ({
  API_URL: '/api',
  getCurrentToken: () => 'tok',
  authFetch: (url) =>
    new Promise((resolve) => {
      const id = /clips\/([^/]+)\//.exec(url)[1];
      mockFetches.push({ id, ok: () => resolve({ ok: true, blob: async () => id }), fail: () => resolve({ ok: false }) });
    }),
}));

const tick = () => new Promise((r) => setTimeout(r, 0));
const lastFetch = (id) => [...mockFetches].reverse().find((f) => f.id === id);
let played;

beforeEach(() => {
  mockFetches.length = 0;
  played = [];
  global.URL.createObjectURL = (b) => `blob:${b}`;
  global.URL.revokeObjectURL = jest.fn();
  // jsdom has no media playback: record what would play
  window.HTMLMediaElement.prototype.pause = function pause() {
    this.dispatchEvent(new Event('pause'));
  };
  window.HTMLMediaElement.prototype.play = function play() {
    played.push(this.getAttribute('src'));
    this.dispatchEvent(new Event('play'));
    return Promise.resolve();
  };
  clipPlayer.reset();
});

test('a clip that failed to load is fetched again on the next tap, not replaced by the last one', async () => {
  const d = clipPlayer.toggle('D');
  await tick();
  lastFetch('D').ok();
  await d;
  expect(played).toEqual(['blob:D']);
  const e1 = clipPlayer.toggle('E');
  await tick();
  lastFetch('E').fail();
  await e1;
  expect(clipPlayer.getState()).toMatchObject({ clipId: 'E', error: 'audio' });
  const e2 = clipPlayer.toggle('E');
  await tick();
  expect(mockFetches.filter((f) => f.id === 'E')).toHaveLength(2);
  lastFetch('E').ok();
  await e2;
  expect(played).toEqual(['blob:D', 'blob:E']);
});

test('the clip tapped last plays, even when an earlier one loads slower', async () => {
  const a = clipPlayer.toggle('A');
  const b = clipPlayer.toggle('B');
  await tick();
  lastFetch('B').ok();
  await b;
  lastFetch('A').ok();
  await a;
  expect(played).toEqual(['blob:B']);
  expect(clipPlayer.getState().clipId).toBe('B');
});

test('a clip still loading when the room is left never starts', async () => {
  const c = clipPlayer.toggle('C');
  await tick();
  clipPlayer.reset();
  lastFetch('C').ok();
  await c;
  expect(played).toEqual([]);
  expect(clipPlayer.getState()).toMatchObject({ clipId: null, playing: false });
  expect(global.URL.revokeObjectURL).toHaveBeenCalledWith('blob:C');
});
